"""Reference-inspired two-line subtitle compositor. Input: timestamped transcript JSON."""
import argparse, json, math, pathlib, subprocess, tempfile
from playwright.sync_api import sync_playwright

HTML = """<!doctype html><meta charset="utf-8"><style>
*{box-sizing:border-box}html,body{margin:0;width:100%;height:100%;overflow:hidden;background:transparent}
#stage{position:absolute;left:0;top:0;width:1080px;height:1920px;transform-origin:0 0}
#cue{position:absolute;width:88%;left:6%;text-align:center;color:white;line-height:1.02;text-shadow:0 2px 8px #0009}
.line{display:block;white-space:nowrap;line-height:1.02;width:max-content;max-width:none;margin:auto}
.word{display:inline-block;white-space:pre}
</style><div id="stage"><div id="cue"></div></div><script>
const modes={
mixed:{y:56,align:'center',fonts:['Georgia','Arial'],sizes:[64,112],weights:[400,800],colors:['#fff','#fff'],italics:[false,false]},
yellow:{y:56,align:'center',fonts:['Georgia','Arial'],sizes:[68,94],weights:[400,700],colors:['#fff','#e9dc34'],italics:[true,true]},
red:{y:49,align:'center',fonts:['Arial','Arial'],sizes:[67,79],weights:[600,800],colors:['#fff','#fff'],italics:[false,false]},
hero:{y:56,align:'left',fonts:['Georgia','Arial'],sizes:[57,112],weights:[400,800],colors:['#fff','#fff'],italics:[false,false]},
documentary:{y:68,align:'center',fonts:['Arial','Arial'],sizes:[46,46],weights:[600,600],colors:['#fff','#fff'],italics:[false,false]},
plain:{y:61,align:'center',fonts:['Arial','Arial'],sizes:[70,70],weights:[600,600],colors:['#fff','#fff'],italics:[false,false]}
};
const el=document.getElementById('cue'), stage=document.getElementById('stage');
let key=null;
window.draw=(cue,t,w,h)=>{
 stage.style.transform='scale('+w/1080+','+h/1920+')';
 if(!cue){el.replaceChildren();key=null;return {lines:0,overflow:false}}
 const m=modes[cue.style]||modes.mixed;
 if(key!==cue.id){
 key=cue.id;el.replaceChildren();el.style.top=m.y+'%';el.style.textAlign=m.align;
 cue.lines.forEach((line,i)=>{
 const idx=cue.lines.length===1&&cue.style!=='documentary'?1:i;
 const d=document.createElement('div');d.className='line';
 Object.assign(d.style,{fontFamily:m.fonts[idx],fontSize:m.sizes[idx]+'px',fontWeight:m.weights[idx],fontStyle:m.italics[idx]?'italic':'normal',color:m.colors[idx],letterSpacing:idx===1?'-2px':'-0.6px',margin:m.align==='left'?'0 auto 0 0':'0 auto'});
 if(cue.style==='red'){d.style.textTransform='uppercase';if(idx===1){d.dataset.block='red';d.style.padding='1px 14px';d.style.textShadow='none'}}
 if(cue.style==='documentary'){d.dataset.block='black';d.style.padding='3px 10px'}
 line.forEach((word,j)=>{const s=document.createElement('span');s.className='word';s.textContent=(j?' ':'')+word.text;s.dataset.start=word.start;d.appendChild(s)});
 el.appendChild(d);
 let size=m.sizes[idx];while(d.scrollWidth>950&&size>14){size-=2;d.style.fontSize=size+'px'}
 });
 }
 [...el.querySelectorAll('.word')].forEach(s=>{
 let p=Math.max(0,Math.min(1,(t-Number(s.dataset.start))/.16));
 let e=1-Math.pow(1-p,3);s.style.opacity=e;s.style.filter='blur('+((cue.style==='yellow'?3:.7)*(1-e))+'px)';
 });
 [...el.children].forEach(d=>{if(d.dataset.block){const a=Number(d.querySelector('.word').style.opacity);d.style.background=d.dataset.block==='red'?'rgba(200,18,38,'+a+')':'rgba(8,8,8,'+a+')'}});
 const stageRect=stage.getBoundingClientRect();const r=[...el.children].map(x=>x.getBoundingClientRect());
 return {lines:r.length,overflow:r.some(x=>x.left<stageRect.left-1||x.right>stageRect.right+1||x.bottom>stageRect.bottom*.82)};
};
</script>"""

def make_cues(words, styles=None):
    """Group actual spoken tokens. Styles are editorial choices by cue index, not fabricated dialogue."""
    groups=[]; current=[]
    for w in words:
        t=str(w["text"]).strip()
        a=float(w["start"]); b=float(w["end"])
        if not t or not math.isfinite(a+b) or a<0 or b<a:
            raise ValueError("Invalid word timing")
        if current and (a-current[-1]["end"]>.45 or a-current[0]["start"]>2.2 or len(current)>=5 or sum(len(x["text"])+1 for x in current)+len(t)>38):
            groups.append(current);current=[]
        current.append({"text":t,"start":a,"end":b})
        if t.endswith((".","?","!")):
            groups.append(current);current=[]
    if current: groups.append(current)
    if any(a["start"]>b["start"] for a,b in zip(words,words[1:])):
        raise ValueError("Unsorted words")
    cues=[]
    for i,g in enumerate(groups):
        # Split by visual length; never insert a third line.
        split=min(range(1,len(g)),key=lambda k:abs(sum(len(x["text"])+1 for x in g[:k])-sum(len(x["text"])+1 for x in g[k:]))) if len(g)>1 else 1
        lines=[g[:split]]+([g[split:]] if split<len(g) else [])
        style=(styles or {}).get(str(i),"mixed")
        if style not in ("mixed","yellow","red","hero","documentary","plain"): raise ValueError("Unknown style")
        end=g[-1]["end"]+.14
        if i+1<len(groups): end=min(end,groups[i+1][0]["start"])
        cues.append({"id":i,"start":g[0]["start"],"end":end,"style":style,"lines":lines})
    return cues

def render(video, transcript, output, width, height, fps, styles, chromium):
    info=json.loads(pathlib.Path(transcript).read_text(encoding="utf8"))
    cues=make_cues(info["words"],styles)
    if not cues: raise ValueError("No words")
    dur=float(subprocess.check_output(["ffprobe","-v","error","-show_entries","format=duration","-of","csv=p=0",video],text=True).strip())
    if cues[-1]["end"]>dur+.5: raise ValueError("Transcript outside video")
    n=math.ceil(dur*fps)
    maxlines=0; overflows=0
    with tempfile.TemporaryDirectory() as tmp:
        with sync_playwright() as p:
            browser=p.chromium.launch(headless=True,executable_path=chromium or None,args=["--no-sandbox"])
            page=browser.new_page(viewport={"width":width,"height":height},device_scale_factor=1)
            page.set_content(HTML);page.evaluate("document.fonts.ready")
            active=0
            for i in range(n):
                t=i/fps
                while active<len(cues) and t>=cues[active]["end"]: active+=1
                cue=cues[active] if active<len(cues) and cues[active]["start"]<=t<cues[active]["end"] else None
                q=page.evaluate("([c,t,w,h])=>window.draw(c,t,w,h)",[cue,t,width,height])
                maxlines=max(maxlines,q["lines"]);overflows+=int(q["overflow"])
                page.screenshot(path=f"{tmp}/{i:06d}.png",omit_background=True,animations="disabled")
            browser.close()
        if maxlines>2 or overflows: raise RuntimeError(f"Layout failed: {maxlines} lines; {overflows} overflow frames")
        vf=f"[0:v]scale={width}:{height}:force_original_aspect_ratio=increase,crop={width}:{height},setsar=1,fps={fps}[base];[base][1:v]overlay=0:0:shortest=1[v]"
        subprocess.run(["ffmpeg","-y","-v","error","-i",video,"-framerate",str(fps),"-i",f"{tmp}/%06d.png","-filter_complex_threads","1","-filter_complex",vf,"-map","[v]","-map","0:a?","-c:v","libx264","-pix_fmt","yuv420p","-c:a","aac","-movflags","+faststart","-t",str(dur),output],check=True)
    report={"frame_count":n,"max_visible_line_containers":maxlines,"overflow_frames":overflows,"cue_count":len(cues),"styles":styles,"cues":cues,"limitation":"layout check only; acoustic alignment and visual equivalence need human review"}
    pathlib.Path(output+".audit.json").write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding="utf8")
    print(json.dumps({k:v for k,v in report.items() if k!="cues"}))

if __name__=="__main__":
    p=argparse.ArgumentParser()
    p.add_argument("video");p.add_argument("transcript");p.add_argument("output")
    p.add_argument("--width",type=int,default=1080);p.add_argument("--height",type=int,default=1920);p.add_argument("--fps",type=int,default=30)
    p.add_argument("--styles");p.add_argument("--chromium")
    a=p.parse_args();render(a.video,a.transcript,a.output,a.width,a.height,a.fps,json.loads(a.styles) if a.styles else None,a.chromium)
