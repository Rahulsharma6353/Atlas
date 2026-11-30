"""One bounded local image job at a time, with a warm reusable GPU worker."""
import json
import os
import re
import subprocess
import threading
import time
import uuid
import math
import shutil
from fractions import Fraction
from pathlib import Path


def validate_job(payload):
    prompt=payload.get("prompt", "")
    negative=payload.get("negative_prompt", "")
    if not isinstance(prompt,str) or not 1<=len(prompt.strip())<=6000:
        raise ValueError("Enter an image prompt (up to 6000 characters)")
    if not isinstance(negative,str) or len(negative)>2000:
        raise ValueError("Negative prompt is too long")
    mode="edit" if payload.get("input_image") or payload.get("previous_image") else "text"
    if mode not in ("text","edit"):
        raise ValueError("Choose text-to-image or image-to-image")
    reference=payload.get("input_image","") or payload.get("previous_image","")
    if mode=="edit" and (not isinstance(reference,str) or not re.fullmatch(r"[a-f0-9]{32}",reference)):
        raise ValueError("Upload a reference image before image-to-image generation")
    size=payload.get("size","1024x1024")
    if size not in ("1024x1024","1152x768","768x1152","768x768"):
        raise ValueError("Choose a supported image size")
    try:
        steps=40
        seed=-1
        guidance=1.0
    except (ValueError,TypeError):
        raise ValueError("Invalid image generation settings")
    if not 10<=steps<=50 or not -1<=seed<=4294967295 or not 1<=guidance<=12:
        raise ValueError("Image settings are outside supported limits")
    width,height=map(int,size.split("x"))
    matches=list(re.finditer(r"(?<![\d.])(\d{1,4}(?:\.\d{1,3})?)\s*[:/]\s*(\d{1,4}(?:\.\d{1,3})?)(?![\d.])",prompt))
    ratio=payload.get("aspect_ratio","")
    if matches: ratio=matches[-1].group(1)+":"+matches[-1].group(2)
    if ratio:
        if not isinstance(ratio,str) or not re.fullmatch(r"\d{1,4}(?:\.\d{1,3})?:\d{1,4}(?:\.\d{1,3})?",ratio): raise ValueError("Use an aspect ratio such as 16:9 or 2.39:1")
        a,b=map(Fraction,ratio.split(":"))
        if not a or not b or not Fraction(1,20)<=a/b<=20: raise ValueError("Use an aspect ratio between 1:20 and 20:1")
        value=float(a/b)
        # Arbitrary ratios must not multiply enormous coprime integers into GPU dimensions.
        width=min(1536,round(math.sqrt(1024*1024*value)))
        height=min(1536,round(width/value))
        width=max(64,round(height*value))
        reduced=a/b
        if max(reduced.numerator,reduced.denominator)<=128:
            n,d=reduced.numerator,reduced.denominator
            unit=max(1,int(min(1536/max(n,d),math.sqrt(1024*1024/(n*d)))))
            width,height=n*unit,d*unit
        ratio=str(ratio)
    history=payload.get("context",[])
    if not isinstance(history,list) or len(history)>6 or any(not isinstance(x,str) or len(x)>6000 for x in history): raise ValueError("Invalid chat context")
    return {"id":uuid.uuid4().hex,"prompt":prompt.strip(),"context":history,"aspect_ratio":ratio,"negative_prompt":negative,"width":width,"height":height,"steps":steps,"seed":seed,"guidance":guidance,"mode":mode,"input_image":reference}


class LocalImages:
    def __init__(self,root):
        self.root=Path(root)
        self.lock=threading.RLock()
        self.process=None
        self.job=None
        self.log=None
        try:
            self.job=json.loads((self.root/"last-job.json").read_text(encoding="utf-8"))
            if self.job.get("state") in ("queued","loading","generating"):
                self.job.update(state="failed",message="Atlas restarted during generation. Send the prompt again.")
        except (OSError,ValueError):
            self.job=None
    def _save_job(self):
        if self.job:
            temp=self.root/"last-job.tmp"
            temp.write_text(json.dumps(self.job,ensure_ascii=False),encoding="utf-8")
            temp.replace(self.root/"last-job.json")
    def save_input(self,payload):
        import base64
        import io
        from PIL import Image, ImageOps
        encoded=payload.get("image","")
        if not isinstance(encoded,str) or len(encoded)>12*1024*1024:
            raise ValueError("Upload a PNG, JPEG or WebP under 8 MB")
        try:
            raw=base64.b64decode(encoded,validate=True)
            if len(raw)>8*1024*1024:
                raise ValueError("Reference image exceeds 8 MB")
            with Image.open(io.BytesIO(raw)) as original:
                if original.format not in ("PNG","JPEG","WEBP") or original.width*original.height>16_000_000:
                    raise ValueError("Use PNG, JPEG or WebP, up to 16 megapixels")
                image=ImageOps.exif_transpose(original).convert("RGB")
                image.thumbnail((2048,2048))
                token=uuid.uuid4().hex
                folder=self.root/"inputs"
                folder.mkdir(parents=True,exist_ok=True)
                image.save(folder/(token+".png"))
                return {"id":token,"image_url":"/api/images/input/"+token+".png","width":image.width,"height":image.height}
        except (OSError,ValueError) as exc:
            raise ValueError("Invalid reference image: " + str(exc)[:160])
    def input_path(self,name):
        if not re.fullmatch(r"[a-f0-9]{32}\.png",name):
            raise ValueError("Invalid reference image")
        return self.root/"inputs"/name
    def status(self):
        with self.lock:
            result=dict(self.job or {"state":"idle","progress":0,"message":"Ready to generate locally"})
            result.update({"model":"Qwen Image 2.1","local":True,"installed":(self.root/"models"/"qwen-image-2.1"/"atlas-install-complete.json").exists() and (self.root/"runtime-ready.json").exists() and (self.root/"first-run-check.json").exists(),"warm":bool(self.process and self.process.poll() is None)})
            if result["state"] in ("queued","loading","generating") and self.process and self.process.poll() is not None:
                self.job.update(state="failed",message="The local image worker stopped. Retry or unload the model.")
                result.update(self.job)
            try:
                installation=json.loads((self.root/"install-status.json").read_text(encoding="utf-8"))
                result["installation"]=installation
                if not result["installed"]:
                    result.update(state="installing",message=installation["message"],progress=installation.get("progress",0))
            except (OSError,ValueError,KeyError):
                pass
            if not result["installed"]:
                try:
                    runtime=json.loads((self.root/"runtime-status.json").read_text(encoding="utf-8"))
                    result["runtime"]=runtime
                    if runtime["state"]=="failed" or result.get("installation",{}).get("state")=="downloaded":
                        result.update(state="failed" if runtime["state"]=="failed" else "installing",message=runtime["message"])
                except (OSError,ValueError,KeyError):
                    pass
            return result
    def submit(self,payload):
        if not (self.root/"engine-config.json").exists():
            raise RuntimeError("The local Qwen engine is not configured")
        job=validate_job(payload)
        if payload.get("previous_image") and not payload.get("input_image"):
            source=self.output_path(job["input_image"]+".png")
            if not source.exists(): raise ValueError("Previous image not found; attach it again")
            (self.root/"inputs").mkdir(exist_ok=True)
            shutil.copyfile(source,self.input_path(job["input_image"]+".png"))
        if job["mode"]=="edit":
            reference=self.input_path(job["input_image"]+".png")
            if not reference.exists():
                raise ValueError("Reference image not found; upload it again")
            from PIL import Image
            with Image.open(reference) as image:
                w,h=image.size
                scale=1024/max(w,h)
                if not job["aspect_ratio"]:
                    job["width"]=max(256,round(w*scale/32)*32)
                    job["height"]=max(256,round(h*scale/32)*32)
        with self.lock:
            if self.job and self.job["state"] in ("queued","loading","generating"):
                raise RuntimeError("An image is already generating. Wait or cancel it.")
            if not self.status()["installed"]:
                raise RuntimeError(self.status()["message"])
            if not self.process or self.process.poll() is not None:
                python=self.root/".venv"/"Scripts"/"python.exe"
                if not python.exists():
                    raise RuntimeError("The local image runtime is not installed")
                if self.log:
                    self.log.close()
                self.log=open(self.root/"worker.log","a",encoding="utf-8")
                self.process=subprocess.Popen([str(python),"-u",str(self.root/"worker.py")],stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=self.log,text=True,encoding="utf-8",env={**os.environ,"ATLAS_IMAGE_PARENT":str(os.getpid()),"HF_HUB_OFFLINE":"1"},creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0))
                threading.Thread(target=self._read,args=(self.process,),daemon=True).start()
            self.job={"id":job["id"],"state":"queued","progress":0,"message":"Starting local image engine","prompt":job["prompt"],"started_at":time.time()}
            self._save_job()
            try:
                self.process.stdin.write(json.dumps(job)+"\n")
                self.process.stdin.flush()
            except (OSError,ValueError):
                self.job.update(state="failed",message="Could not send the task to the image worker")
                raise RuntimeError(self.job["message"])
            return self.status()
    def _read(self,process):
        for line in process.stdout:
            try:
                update=json.loads(line)
                if not isinstance(update,dict) or update.get("state") not in ("loading","generating","completed","failed"):
                    continue
                with self.lock:
                    if process is self.process and self.job and self.job["state"] not in ("cancelled",):
                        self.job.update(update)
                        self._save_job()
            except ValueError:
                continue
    def unload(self, expected_job_id=None):
        with self.lock:
            if expected_job_id is not None and (not self.job or self.job['id'] != expected_job_id):
                return self.status()
            if self.process and self.process.poll() is None:
                self.process.terminate()
                try:
                    self.process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    self.process.kill()
            self.process=None
            if self.log:
                self.log.close()
                self.log=None
            if self.job and self.job["state"] in ("queued","loading","generating"):
                self.job.update(state="cancelled",message="Generation cancelled; GPU model unloaded")
                self._save_job()
            return self.status()
    def output_path(self,name):
        if not re.fullmatch(r"[a-f0-9]{32}\.png",name):
            raise ValueError("Invalid image file")
        path=(self.root/"outputs"/name).resolve()
        if not path.is_relative_to((self.root/"outputs").resolve()):
            raise ValueError("Invalid image path")
        return path
