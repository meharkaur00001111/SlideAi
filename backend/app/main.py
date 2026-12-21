import os, uuid, logging
import time
from collections import defaultdict, deque
from threading import Lock
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlsplit
from fastapi import FastAPI, Depends, HTTPException, Header, UploadFile, File, Request
from fastapi.responses import Response
from fastapi.middleware.cors import CORSMiddleware
import jwt
from jwt.exceptions import InvalidTokenError
import bcrypt
from sqlalchemy import inspect, text
from sqlalchemy.orm import Session
from .database import Base, engine, get_db, SessionLocal
from .models import User, Presentation, GenerationJob, ReferenceDocument, RevokedToken, PresentationImage
from .schemas import Register, Login, GenerateRequest, GeminiKeyInput, PresentationUpdate, SlideEditInstruction, Slide, ReorderSlides
from .generation import generate
from .ai_client import call_gemini_json, create_gemini_client, get_gemini_api_key, has_gemini_api_key, is_retryable_gemini_error, retry_pause, use_gemini_api_key
from .key_vault import decrypt_gemini_key, encrypt_gemini_key, gemini_key_summary
from .export import pptx_bytes, pdf_bytes
from .rag import index_document, retrieve as retrieve_chunks, delete_document
from .image_service import image_for_slide
from .generation import GenerationCancelled
from .error_messages import generation_error_message

app=FastAPI(title="PPT AI Presentation Studio",version="1.0.0")
logger=logging.getLogger("gammaai")

origins=[x.strip() for x in os.getenv("CORS_ALLOWED_ORIGINS","http://localhost:3000,http://127.0.0.1:3000").split(",") if x.strip()]
app.add_middleware(CORSMiddleware,allow_origins=origins,allow_credentials=True,allow_methods=["GET","POST","PUT","DELETE","OPTIONS"],allow_headers=["Authorization","Content-Type"])
SECRET=os.getenv("SECRET_KEY","local-development-secret-change-before-deployment")
if os.getenv("APP_ENV", "development").lower()=="production" and len(SECRET)<32:
    raise RuntimeError("Production requires a SECRET_KEY of at least 32 characters")
if os.getenv("APP_ENV", "development").lower()=="production":
    if any(marker in SECRET.lower() for marker in ("replace-with","change-me","placeholder","example-secret")) or len(set(SECRET))<16:
        raise RuntimeError("Production SECRET_KEY must be unique random material, not a placeholder")
    if os.getenv("DATABASE_URL", "").startswith("sqlite:") or not os.getenv("DATABASE_URL"):
        raise RuntimeError("Production requires a configured PostgreSQL DATABASE_URL")
    for origin in origins:
        parsed=urlsplit(origin)
        if parsed.scheme!="https" or not parsed.hostname or parsed.path not in ("","/") or parsed.query or parsed.fragment or parsed.username or parsed.password or "*" in parsed.netloc:
            raise RuntimeError("Production CORS origins must be exact HTTPS origins")
ALGORITHM="HS256"
executor=ThreadPoolExecutor(max_workers=int(os.getenv("GENERATION_WORKERS","2")),thread_name_prefix="gamma-generation")
login_failures=defaultdict(deque)
login_lock=Lock()

@app.on_event("startup")
def initialize_tables():
    Base.metadata.create_all(bind=engine)
    columns={column["name"] for column in inspect(engine).get_columns("users")}
    if "gemini_key_encrypted" not in columns:
        with engine.begin() as connection:
            connection.execute(text("ALTER TABLE users ADD COLUMN gemini_key_encrypted TEXT"))

@app.on_event("startup")
def mark_interrupted_jobs():
    with SessionLocal() as db:
        if os.getenv("JOB_QUEUE_MODE","local").lower()!="celery":
            db.query(GenerationJob).filter(GenerationJob.status.in_(["queued","running"])).update(
                {"status":"failed","stage":"Interrupted by backend restart","error":"The backend restarted before this job completed. Start a new generation."},
                synchronize_session=False,
            )
        db.query(RevokedToken).filter(RevokedToken.expires_at<datetime.now(timezone.utc)).delete(synchronize_session=False)
        db.commit()

def token(user):
    now=datetime.now(timezone.utc)
    expires=now+timedelta(minutes=int(os.getenv("ACCESS_TOKEN_EXPIRE_MINUTES","1440")))
    return jwt.encode({"sub":user.id,"jti":str(uuid.uuid4()),"iat":now,"exp":expires},SECRET,algorithm=ALGORITHM)
def current_user(authorization:str|None=Header(default=None),db:Session=Depends(get_db)):
    if not authorization or not authorization.startswith("Bearer "): raise HTTPException(401,"Sign in to continue")
    try: payload=jwt.decode(authorization[7:],SECRET,algorithms=[ALGORITHM]); uid=payload.get("sub")
    except InvalidTokenError: raise HTTPException(401,"Session expired")
    if not payload.get("jti") or db.get(RevokedToken,payload["jti"]): raise HTTPException(401,"Session expired")
    user=db.get(User,uid)
    if not user: raise HTTPException(401,"User not found")
    return user
def public(p): return {"id":p.id,"title":p.title,"prompt":p.prompt,"slides":p.slides,"theme":p.theme,"updated_at":p.updated_at.isoformat()}
def owned(db,pid,user):
    p=db.query(Presentation).filter_by(id=pid,user_id=user.id).first()
    if not p: raise HTTPException(404,"Presentation not found")
    return p

def prune_images(db,user_id,candidate_ids):
    if not candidate_ids: return
    used={slide.get("image_asset_id") for project in db.query(Presentation).filter_by(user_id=user_id).all() for slide in project.slides}
    for asset_id in candidate_ids:
        if asset_id not in used:
            asset=db.query(PresentationImage).filter_by(id=asset_id,user_id=user_id).first()
            if asset: db.delete(asset)

def add_generated_visuals(slides,user_id,db,progress_callback):
    provider=os.getenv("IMAGE_PROVIDER","auto").strip().lower()
    if provider=="none":
        progress_callback("Slide image selection disabled")
        return slides
    if not os.getenv("UNSPLASH_ACCESS_KEY") and not os.getenv("PEXELS_API_KEY") and not has_gemini_api_key():
        progress_callback("No image provider configured; generated image descriptions remain available for editing")
        return slides
    if provider=="unsplash" and not os.getenv("UNSPLASH_ACCESS_KEY"):
        progress_callback("Unsplash image search unavailable: UNSPLASH_ACCESS_KEY is not configured")
        return slides
    if provider=="pexels" and not os.getenv("PEXELS_API_KEY"):
        progress_callback("Pexels image search unavailable: PEXELS_API_KEY is not configured")
        return slides
    if provider=="gemini" and not has_gemini_api_key():
        progress_callback("Gemini image generation unavailable: GEMINI_API_KEY is not configured")
        return slides
    maximum=max(1,min(10,int(os.getenv("MAX_AUTO_IMAGES_PER_DECK","8"))))
    used_ids=set()
    processed=0
    remaining=max(0,maximum-sum(bool(slide.get("image_asset_id")) for slide in slides))
    for index,slide in enumerate(slides):
        if processed>=remaining: break
        if slide.get("image_asset_id") or slide.get("chart_data"): continue
        layout=(slide.get("layout_type") or slide.get("slide_type") or "").lower().replace("-","_")
        if layout in {"cover","title","conclusion","thank_you","thanks","quote","quotation","section_divider","section"}: continue
        description=(slide.get("image_description") or slide.get("title") or "Presentation concept")[:700]
        progress_callback(f"Selecting a visual for slide {index+1}")
        try:
            result=image_for_slide(description,used_ids)
        except Exception as exc:
            logger.warning("Slide image provider failed for slide %s (%s)",index+1,type(exc).__name__)
            progress_callback(f"Visual unavailable for slide {index+1}; continuing without an image")
            processed+=1
            continue
        processed+=1
        if not result:
            progress_callback(f"No visual returned for slide {index+1}; continuing without an image")
            continue
        content,source=result
        asset=PresentationImage(user_id=user_id,mime_type="image/png",content=content)
        db.add(asset); db.flush()
        slide["image_asset_id"]=asset.id
        slide["image_description"]=slide.get("image_description") or description
        slide["image_source"]={key:value for key,value in source.items() if key!="provider_id"}
        progress_callback(f"Visual added to slide {index+1}")
    return slides

@app.get("/health")
def health(): return {"status":"healthy","app":"PPT AI","llm_configured":bool(os.getenv("GEMINI_API_KEY")),"images_configured":bool(os.getenv("UNSPLASH_ACCESS_KEY") or os.getenv("PEXELS_API_KEY") or os.getenv("GEMINI_API_KEY")),"unsplash_configured":bool(os.getenv("UNSPLASH_ACCESS_KEY")),"job_queue_mode":os.getenv("JOB_QUEUE_MODE","local")}

@app.post("/auth/register")
def register(data:Register,db:Session=Depends(get_db)):
    email=data.email.strip().lower()
    if len(data.password.encode("utf-8"))>72: raise HTTPException(422,"Password must be at most 72 UTF-8 bytes")
    if db.query(User).filter_by(email=email).first(): raise HTTPException(409,"Email is already registered")
    password_hash=bcrypt.hashpw(data.password.encode("utf-8"),bcrypt.gensalt(rounds=12)).decode("ascii")
    user=User(email=email,name=data.name.strip(),password_hash=password_hash); db.add(user); db.commit(); db.refresh(user)
    return {"access_token":token(user),"token_type":"bearer","user":{"id":user.id,"email":user.email,"name":user.name}}

@app.post("/auth/login")
def login(data:Login,request:Request,db:Session=Depends(get_db)):
    if len(data.password.encode("utf-8"))>72: raise HTTPException(401,"Email or password is incorrect")
    client_ip=request.client.host if request.client else "unknown"
    rate_key=f"{data.email.strip().lower()}:{client_ip}"; now=time.monotonic(); window=900
    with login_lock:
        failures=login_failures[rate_key]
        while failures and now-failures[0]>=window: failures.popleft()
        if len(failures)>=5: raise HTTPException(429,"Too many sign-in attempts. Try again later.")
    user=db.query(User).filter_by(email=data.email.strip().lower()).first()
    if not user or not bcrypt.checkpw(data.password.encode("utf-8"),user.password_hash.encode("ascii")):
        with login_lock: login_failures[rate_key].append(now)
        raise HTTPException(401,"Email or password is incorrect")
    with login_lock: login_failures.pop(rate_key,None)
    return {"access_token":token(user),"token_type":"bearer","user":{"id":user.id,"email":user.email,"name":user.name}}

@app.get("/auth/me")
def me(user=Depends(current_user)): return {"id":user.id,"email":user.email,"name":user.name}

@app.get("/auth/gemini-key")
def gemini_key_status(user=Depends(current_user)):
    try:
        return gemini_key_summary(user.gemini_key_encrypted)
    except RuntimeError as exc:
        raise HTTPException(409,str(exc)) from exc

@app.put("/auth/gemini-key")
def save_gemini_key(data:GeminiKeyInput,user=Depends(current_user),db:Session=Depends(get_db)):
    try:
        user.gemini_key_encrypted=encrypt_gemini_key(data.api_key)
    except ValueError as exc:
        raise HTTPException(422,str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(503,str(exc)) from exc
    db.commit()
    return gemini_key_summary(user.gemini_key_encrypted)

@app.delete("/auth/gemini-key")
def remove_gemini_key(user=Depends(current_user),db:Session=Depends(get_db)):
    user.gemini_key_encrypted=None
    db.commit()
    return {"configured":False,"last4":None}

@app.post("/auth/logout",status_code=204)
def logout(authorization:str|None=Header(default=None),user=Depends(current_user),db:Session=Depends(get_db)):
    payload=jwt.decode(authorization[7:],SECRET,algorithms=[ALGORITHM])
    expiry=datetime.fromtimestamp(payload["exp"],timezone.utc)
    db.add(RevokedToken(jti=payload["jti"],user_id=user.id,expires_at=expiry)); db.commit()
    return Response(status_code=204)

def run_generation(job_id:str,propagate_errors:bool=False):
    with SessionLocal() as key_db:
        job=key_db.get(GenerationJob,job_id)
        if not job: return
        owner=key_db.get(User,job.user_id)
        encrypted=owner.gemini_key_encrypted if owner else None
    if not encrypted:
        with SessionLocal() as key_db:
            job=key_db.get(GenerationJob,job_id)
            if job:
                job.status="failed"; job.stage="Personal Gemini key required"; job.error="Add your personal Gemini API key before generating a presentation."; key_db.commit()
        return
    try:
        user_key=decrypt_gemini_key(encrypted) if encrypted else None
    except RuntimeError as exc:
        with SessionLocal() as key_db:
            job=key_db.get(GenerationJob,job_id)
            if job:
                job.status="failed"; job.stage="Gemini key unavailable"; job.error=str(exc); key_db.commit()
        return
    with use_gemini_api_key(user_key):
        return _run_generation(job_id,propagate_errors)

def _run_generation(job_id:str,propagate_errors:bool=False):
    db=SessionLocal()
    try:
        job=db.get(GenerationJob,job_id)
        if not job or job.cancel_requested: return
        job.status="running"; job.stage="Understanding your prompt"; job.progress=[job.stage]; job.error=None; db.commit()
        req=GenerateRequest.model_validate(job.request_data)
        if req.document_ids:
            job.stage="Retrieving source passages"; job.progress=job.progress+[job.stage]; db.commit()
        docs=db.query(ReferenceDocument).filter(ReferenceDocument.user_id==job.user_id,ReferenceDocument.id.in_(req.document_ids or ["__none__"])).all()
        context=retrieve_chunks(job.user_id,[d.id for d in docs],req.prompt,limit=8) if docs else []
        if req.document_ids and not context:
            job.status="failed"; job.stage="No reference passages found"; job.error="No matching passages were found in the selected documents."; db.commit(); return
        def update_stage(stage):
            db.refresh(job)
            if job.cancel_requested: return
            job.stage=stage
            if stage not in job.progress: job.progress=job.progress+[stage]
            db.commit()
        def is_cancelled():
            db.refresh(job)
            return job.cancel_requested
        slides,graph_progress=generate(req,context,on_progress=update_stage,cancelled=is_cancelled,thread_id=job_id)
        db.refresh(job)
        if job.cancel_requested:
            job.status="cancelled"; job.stage="Cancelled"; db.commit(); return
        if req.image_search:
            slides=add_generated_visuals(slides,job.user_id,db,update_stage)
        else:
            update_stage("Slide image search skipped by request")
        db.refresh(job)
        if job.cancel_requested:
            db.rollback(); job=db.get(GenerationJob,job_id); job.status="cancelled"; job.stage="Cancelled"; db.commit(); return
        title=slides[0].get("title",req.prompt) if slides else req.prompt
        presentation=Presentation(user_id=job.user_id,title=title[:120],prompt=req.prompt,slides=slides,theme=req.theme)
        db.add(presentation); db.flush()
        job.status="completed"; job.stage="Presentation ready"; job.progress=list(dict.fromkeys(job.progress+graph_progress+ [job.stage])); job.presentation_id=presentation.id; job.error=None; db.commit()
    except GenerationCancelled:
        db.rollback(); job=db.get(GenerationJob,job_id)
        if job: job.status="cancelled"; job.stage="Cancelled"; db.commit()
    except Exception as exc:
        db.rollback(); job=db.get(GenerationJob,job_id)
        if job:
            job.status="failed"; job.stage="Generation failed"
            job.error=generation_error_message(exc)
            db.commit()
        logger.warning("Generation job %s failed (%s)",job_id,type(exc).__name__)
        if propagate_errors: raise
    finally: db.close()

@app.post("/generate",status_code=202)
def start_generation(req:GenerateRequest,user=Depends(current_user),db:Session=Depends(get_db)):
    if not user.gemini_key_encrypted:
        raise HTTPException(428,"Add your personal Gemini API key using the Gemini key button before generating a presentation.")
    try:
        decrypt_gemini_key(user.gemini_key_encrypted)
    except RuntimeError as exc:
        raise HTTPException(409,"Your saved Gemini key cannot be read. Remove it and add your personal key again.") from exc
    active=db.query(GenerationJob).filter(GenerationJob.user_id==user.id,GenerationJob.status.in_(["queued","running"])).count()
    if active>=2: raise HTTPException(429,"You already have two active generation jobs")
    if req.document_ids:
        count=db.query(ReferenceDocument).filter(ReferenceDocument.user_id==user.id,ReferenceDocument.id.in_(req.document_ids)).count()
        if count!=len(set(req.document_ids)): raise HTTPException(404,"One or more reference documents are unavailable")
    job=GenerationJob(user_id=user.id,request_data=req.model_dump(),progress=["Queued"])
    db.add(job); db.commit(); db.refresh(job)
    try:
        from .celery_app import enqueue_generation
        queue=enqueue_generation(job.id)
        if queue=="local": executor.submit(run_generation,job.id)
    except Exception as exc:
        job.status="failed"; job.stage="Queue unavailable"; job.error="The configured job queue is unavailable. Start Redis/Celery or set JOB_QUEUE_MODE=local."; db.commit()
        raise HTTPException(503,job.error) from exc
    return {"job_id":job.id,"status":job.status,"progress":job.progress}

@app.get("/generate/{job_id}/status")
def generation_status(job_id:str,user=Depends(current_user)):
    from .database import SessionLocal as LocalSession
    with LocalSession() as db:
        job=db.query(GenerationJob).filter_by(id=job_id,user_id=user.id).first()
        if not job: raise HTTPException(404,"Generation job not found")
        return {"job_id":job.id,"status":job.status,"stage":job.stage,"progress":job.progress,"presentation_id":job.presentation_id,"error":job.error}

@app.post("/generate/{job_id}/cancel")
def cancel_generation(job_id:str,user=Depends(current_user)):
    from .database import SessionLocal as LocalSession
    with LocalSession() as db:
        job=db.query(GenerationJob).filter_by(id=job_id,user_id=user.id).first()
        if not job: raise HTTPException(404,"Generation job not found")
        if job.status in {"queued","running"}:
            job.cancel_requested=True
            if job.status=="queued": job.status="cancelled"; job.stage="Cancelled"
            db.commit()
        return {"job_id":job.id,"status":job.status,"stage":job.stage,"progress":job.progress}

@app.get("/presentations")
def list_presentations(user=Depends(current_user),db:Session=Depends(get_db)):
    return [public(p) for p in db.query(Presentation).filter_by(user_id=user.id).order_by(Presentation.updated_at.desc()).all()]

@app.get("/presentations/{pid}")
def get_presentation(pid:str,user=Depends(current_user),db:Session=Depends(get_db)): return public(owned(db,pid,user))

@app.put("/presentations/{pid}")
def update_presentation(pid:str,data:PresentationUpdate,user=Depends(current_user),db:Session=Depends(get_db)):
    p=owned(db,pid,user)
    if data.title is not None: p.title=data.title
    if data.slides is not None: p.slides=[s.model_dump() for s in data.slides]
    if data.theme is not None: p.theme=data.theme
    db.commit(); db.refresh(p); return public(p)

@app.delete("/presentations/{pid}")
def delete_presentation(pid:str,user=Depends(current_user),db:Session=Depends(get_db)):
    p=owned(db,pid,user); image_ids={s.get("image_asset_id") for s in p.slides if s.get("image_asset_id")}; db.delete(p); db.flush(); prune_images(db,user.id,image_ids); db.commit(); return {"deleted":True}

@app.post("/presentations/{pid}/duplicate")
def duplicate_presentation(pid:str,user=Depends(current_user),db:Session=Depends(get_db)):
    source=owned(db,pid,user); copy=Presentation(user_id=user.id,title=source.title+" copy",prompt=source.prompt,slides=source.slides,theme=source.theme); db.add(copy); db.commit(); db.refresh(copy); return public(copy)

@app.post("/presentations/{pid}/slides")
def add_slide(pid:str,user=Depends(current_user),db:Session=Depends(get_db)):
    p=owned(db,pid,user); slides=list(p.slides); slides.append({"id":str(uuid.uuid4()),"title":"New slide","subtitle":"","slide_type":"content","body":"Add your content here.","bullets":[],"speaker_notes":"","image_description":""}); p.slides=slides; db.commit(); db.refresh(p); return public(p)

@app.put("/presentations/{pid}/slides/{slide_id}")
def update_slide(pid:str,slide_id:str,data:Slide,user=Depends(current_user),db:Session=Depends(get_db)):
    if data.id!=slide_id: raise HTTPException(422,"Slide ID cannot be changed")
    p=owned(db,pid,user); slides=list(p.slides); index=next((i for i,s in enumerate(slides) if s.get("id")==slide_id),None)
    if index is None: raise HTTPException(404,"Slide not found")
    slides[index]=data.model_dump(); p.slides=slides; db.commit(); return public(p)

@app.delete("/presentations/{pid}/slides/{slide_id}")
def delete_slide(pid:str,slide_id:str,user=Depends(current_user),db:Session=Depends(get_db)):
    p=owned(db,pid,user)
    if len(p.slides)<=1: raise HTTPException(400,"A presentation must have at least one slide")
    slides=[s for s in p.slides if s.get("id")!=slide_id]
    if len(slides)==len(p.slides): raise HTTPException(404,"Slide not found")
    p.slides=slides; db.commit(); return public(p)

@app.post("/presentations/{pid}/slides/reorder")
def reorder_slides(pid:str,data:ReorderSlides,user=Depends(current_user),db:Session=Depends(get_db)):
    p=owned(db,pid,user); by_id={slide.get("id"):slide for slide in p.slides}
    if len(data.slide_ids)!=len(p.slides) or len(set(data.slide_ids))!=len(data.slide_ids) or set(data.slide_ids)!=set(by_id):
        raise HTTPException(422,"Provide every slide ID exactly once")
    p.slides=[by_id[slide_id] for slide_id in data.slide_ids]; db.commit(); return public(p)

@app.put("/presentations/{pid}/slides/{slide_id}/image")
async def replace_slide_image(pid:str,slide_id:str,file:UploadFile=File(...),user=Depends(current_user),db:Session=Depends(get_db)):
    raw=await file.read(5*1024*1024+1)
    return store_slide_image(pid,slide_id,file.filename or "image",raw,user,db)

@app.post("/presentations/{pid}/slides/{slide_id}/image/search")
def search_slide_image(pid:str,slide_id:str,user=Depends(current_user),db:Session=Depends(get_db)):
    presentation=owned(db,pid,user)
    slides=list(presentation.slides)
    index=next((i for i,item in enumerate(slides) if item.get("id")==slide_id),None)
    if index is None: raise HTTPException(404,"Slide not found")
    api_key=decrypt_gemini_key(user.gemini_key_encrypted) if user.gemini_key_encrypted else None
    description=(slides[index].get("image_description") or slides[index].get("title") or presentation.prompt)[:700]
    try:
        with use_gemini_api_key(api_key):
            result=image_for_slide(description,set())
    except Exception as exc:
        logger.warning("Slide image search failed (%s)",type(exc).__name__)
        raise HTTPException(502,"Image search failed. Check the configured image provider and try again.") from exc
    if not result:
        raise HTTPException(404,"No image was found. Try a more specific image description or upload a picture.")
    content,source=result
    asset=PresentationImage(user_id=user.id,mime_type="image/png",content=content)
    db.add(asset); db.flush()
    old_id=slides[index].get("image_asset_id")
    slides[index]={**slides[index],"image_asset_id":asset.id,"image_description":slides[index].get("image_description") or description,"image_source":{key:value for key,value in source.items() if key!="provider_id"}}
    presentation.slides=slides
    db.flush(); prune_images(db,user.id,{old_id} if old_id else set()); db.commit(); db.refresh(presentation)
    return public(presentation)

@app.post("/presentations/{pid}/images/search")
def search_missing_images(pid:str,user=Depends(current_user),db:Session=Depends(get_db)):
    presentation=owned(db,pid,user)
    slides=list(presentation.slides)
    maximum=max(1,min(10,int(os.getenv("MAX_AUTO_IMAGES_PER_DECK","8"))))
    existing=sum(bool(slide.get("image_asset_id")) for slide in slides)
    capacity=max(0,maximum-existing)
    eligible=[]
    for index,slide in enumerate(slides):
        layout=(slide.get("layout_type") or slide.get("slide_type") or "").lower().replace("-","_")
        if slide.get("image_asset_id") or slide.get("chart_data") or layout in {"cover","title","conclusion","thank_you","thanks","quote","quotation","section_divider","section"}:
            continue
        eligible.append((index,slide))
    eligible=eligible[:capacity]
    if not eligible:
        return {"presentation":public(presentation),"added":0,"message":"No eligible slides need pictures, or the deck already reached its image limit."}
    api_key=decrypt_gemini_key(user.gemini_key_encrypted) if user.gemini_key_encrypted else None
    def fetch_visual(description):
        with use_gemini_api_key(api_key):
            return image_for_slide(description,set())
    futures=[(index,slide,executor.submit(fetch_visual,(slide.get("image_description") or slide.get("title") or presentation.prompt)[:700])) for index,slide in eligible]
    added=0
    for index,slide,future in futures:
        try:
            result=future.result()
        except Exception as exc:
            logger.warning("Bulk slide image search failed for slide %s (%s)",index+1,type(exc).__name__)
            continue
        if not result: continue
        content,source=result
        asset=PresentationImage(user_id=user.id,mime_type="image/png",content=content)
        db.add(asset); db.flush()
        slides[index]={**slide,"image_asset_id":asset.id,"image_description":slide.get("image_description") or slide.get("title") or presentation.prompt,"image_source":{key:value for key,value in source.items() if key!="provider_id"}}
        added+=1
    if added:
        presentation.slides=slides; db.commit(); db.refresh(presentation)
    return {"presentation":public(presentation),"added":added,"message":"Pictures added to eligible slides." if added else "No pictures were returned. Check the configured image provider and try again."}

def store_slide_image(pid:str,slide_id:str,filename:str,raw:bytes,user,db:Session):
    p=owned(db,pid,user); slides=list(p.slides); index=next((i for i,s in enumerate(slides) if s.get("id")==slide_id),None)
    if index is None: raise HTTPException(404,"Slide not found")
    if len(raw)>5*1024*1024: raise HTTPException(413,"Images must be 5 MB or smaller")
    try:
        from PIL import Image, ImageOps
        from io import BytesIO
        image=Image.open(BytesIO(raw))
        if image.format not in {"PNG","JPEG","WEBP"} or image.width*image.height>40_000_000:
            raise ValueError("Unsupported image format or dimensions")
        image=ImageOps.exif_transpose(image).convert("RGB")
        image.thumbnail((1600,900),Image.Resampling.LANCZOS)
        normalized=BytesIO(); image.save(normalized,format="PNG",optimize=True); content=normalized.getvalue()
    except Exception as exc: raise HTTPException(415,"Upload a valid PNG, JPEG, or WebP image") from exc
    asset=PresentationImage(user_id=user.id,mime_type="image/png",content=content); db.add(asset); db.flush()
    old_id=slides[index].get("image_asset_id")
    slides[index]={**slides[index],"image_asset_id":asset.id,"image_description":slides[index].get("image_description") or "User uploaded supporting slide image"}
    p.slides=slides; db.flush(); prune_images(db,user.id,{old_id} if old_id else set()); db.commit(); db.refresh(p)
    return public(p)

@app.get("/presentations/{pid}/slides/{slide_id}/image")
def get_slide_image(pid:str,slide_id:str,user=Depends(current_user),db:Session=Depends(get_db)):
    p=owned(db,pid,user); slide=next((s for s in p.slides if s.get("id")==slide_id),None)
    if not slide or not slide.get("image_asset_id"): raise HTTPException(404,"Slide image not found")
    asset=db.query(PresentationImage).filter_by(id=slide["image_asset_id"],user_id=user.id).first()
    if not asset: raise HTTPException(404,"Slide image not found")
    return Response(asset.content,media_type=asset.mime_type,headers={"Cache-Control":"private, max-age=300"})

@app.delete("/presentations/{pid}/slides/{slide_id}/image")
def remove_slide_image(pid:str,slide_id:str,user=Depends(current_user),db:Session=Depends(get_db)):
    p=owned(db,pid,user); slides=list(p.slides); index=next((i for i,s in enumerate(slides) if s.get("id")==slide_id),None)
    if index is None: raise HTTPException(404,"Slide not found")
    old_id=slides[index].get("image_asset_id")
    slides[index]={key:value for key,value in slides[index].items() if key!="image_asset_id"}
    p.slides=slides; db.flush(); prune_images(db,user.id,{old_id} if old_id else set()); db.commit(); return public(p)

@app.post("/presentations/{pid}/slides/{slide_id}/ai-edit")
def ai_edit_slide(pid:str,slide_id:str,data:SlideEditInstruction,user=Depends(current_user),db:Session=Depends(get_db)):
    p=owned(db,pid,user); original=next((s for s in p.slides if s.get("id")==slide_id),None)
    if original is None: raise HTTPException(404,"Slide not found")
    user_key=decrypt_gemini_key(user.gemini_key_encrypted) if user.gemini_key_encrypted else None
    if not user_key: raise HTTPException(428,"Add your personal Gemini API key using the Gemini key button to use AI slide editing.")
    try:
        client=create_gemini_client(user_key)
        instruction=("Edit only the selected slide. Preserve its topic. Return a JSON object containing only changed fields. "
                     "Use strings for title, subtitle, slide_type, layout_type, body, speaker_notes and image_description. "
                     "Use arrays of strings for bullets and source_references. chart_data may be null. "
                     "For picture requests, describe the desired image in image_description; do not invent image IDs or URLs. "
                     "Do not invent statistics or citations.")
        last_error=None; updated=None
        for attempt in range(3):
            try:
                candidate=call_gemini_json(client,model=os.getenv("GEMINI_MODEL","gemini-3.8-flash"),system_instruction=instruction,contents={"slide":original,"user_instruction":data.instruction})
                updated=Slide.model_validate({**original,**candidate,"id":slide_id}).model_dump()
                break
            except Exception as exc:
                last_error=exc
                if attempt<2 and is_retryable_gemini_error(exc):
                    instruction += " Return a valid JSON object matching the specified field types."
                    retry_pause(attempt)
                    continue
                raise
        if updated is None: raise RuntimeError("Gemini slide edit failed") from last_error
        updated["image_asset_id"]=original.get("image_asset_id")
        allowed={ref for slide in p.slides for ref in slide.get("source_references",[])}
        updated["source_references"]=[ref for ref in updated.get("source_references",[]) if ref in allowed]
        chart=updated.get("chart_data")
        if chart and chart.get("source_reference") not in allowed and not chart.get("illustrative"):
            updated["chart_data"]=None
        return {"candidate":updated,"persisted":False}
    except Exception as exc:
        code=getattr(exc,"status_code",None)
        if code==429: detail="Gemini rate limit reached. Wait and retry the slide edit."
        elif code in {401,403}: detail="Gemini rejected your personal API key. Check or replace it in Gemini key settings."
        elif "timeout" in type(exc).__name__.lower(): detail="The Gemini slide edit timed out. Retry the request."
        else: detail="The model could not produce a valid slide revision after retries."
        raise HTTPException(502,detail) from exc

@app.post("/documents/upload",status_code=201)
async def upload_reference(file:UploadFile=File(...),user=Depends(current_user),db:Session=Depends(get_db)):
    suffix=Path(file.filename or "").suffix.lower()
    if suffix not in {".pdf",".docx",".txt"}: raise HTTPException(415,"Upload a PDF, DOCX, or TXT document")
    raw=await file.read(10*1024*1024+1)
    return ingest_reference(file.filename or "reference",raw,user,db)

def ingest_reference(filename:str,raw:bytes,user,db:Session):
    suffix=Path(filename).suffix.lower()
    if suffix not in {".pdf",".docx",".txt"}: raise HTTPException(415,"Upload a PDF, DOCX, or TXT document")
    if len(raw)>10*1024*1024: raise HTTPException(413,"Document must be 10 MB or smaller")
    try:
        if suffix==".pdf":
            from pypdf import PdfReader
            import io
            text="\n".join(page.extract_text() or "" for page in PdfReader(io.BytesIO(raw)).pages)
        elif suffix==".docx":
            from docx import Document as Doc
            import io
            text="\n".join(paragraph.text for paragraph in Doc(io.BytesIO(raw)).paragraphs)
        else: text=raw.decode("utf-8")
    except Exception as exc: raise HTTPException(422,"Could not extract text from this document") from exc
    if not text.strip(): raise HTTPException(422,"No readable text was found")
    document=ReferenceDocument(user_id=user.id,filename=Path(filename).name[:255],extracted_text=text)
    db.add(document); db.flush()
    try:
        chunks=index_document(user.id,document.id,document.filename,text)
    except Exception as exc:
        db.rollback(); raise HTTPException(503,"Document indexing is unavailable; check Chroma storage configuration") from exc
    db.commit(); db.refresh(document)
    return {"id":document.id,"filename":document.filename,"characters":len(text),"chunks":chunks,"created_at":document.created_at.isoformat()}

@app.get("/documents")
def list_reference_documents(user=Depends(current_user),db:Session=Depends(get_db)):
    docs=db.query(ReferenceDocument).filter_by(user_id=user.id).order_by(ReferenceDocument.created_at.desc()).all()
    return [{"id":d.id,"filename":d.filename,"characters":len(d.extracted_text),"created_at":d.created_at.isoformat()} for d in docs]

@app.delete("/documents/{document_id}")
def remove_reference_document(document_id:str,user=Depends(current_user),db:Session=Depends(get_db)):
    doc=db.query(ReferenceDocument).filter_by(id=document_id,user_id=user.id).first()
    if not doc: raise HTTPException(404,"Reference document not found")
    try: delete_document(doc.id,user.id)
    except Exception as exc: raise HTTPException(503,"Document index is unavailable") from exc
    db.delete(doc); db.commit(); return {"deleted":True,"id":document_id}

@app.post("/presentations/{pid}/export/pptx")
def export_pptx(pid:str,user=Depends(current_user),db:Session=Depends(get_db)):
    p=owned(db,pid,user); ids={s.get("image_asset_id") for s in p.slides if s.get("image_asset_id")}
    images={image.id:image.content for image in db.query(PresentationImage).filter(PresentationImage.user_id==user.id,PresentationImage.id.in_(ids)).all()} if ids else {}
    payload=pptx_bytes(p.title,p.slides,p.theme,images)
    return Response(payload,media_type="application/vnd.openxmlformats-officedocument.presentationml.presentation",headers={"Content-Disposition":f'attachment; filename="presentation-{p.id[:8]}.pptx"'})

@app.post("/presentations/{pid}/export/pdf")
def export_pdf(pid:str,user=Depends(current_user),db:Session=Depends(get_db)):
    p=owned(db,pid,user); ids={s.get("image_asset_id") for s in p.slides if s.get("image_asset_id")}
    images={image.id:image.content for image in db.query(PresentationImage).filter(PresentationImage.user_id==user.id,PresentationImage.id.in_(ids)).all()} if ids else {}
    try: payload=pdf_bytes(p.title,p.slides,p.theme,images)
    except Exception as exc: raise HTTPException(500,"PDF export failed") from exc
    return Response(payload,media_type="application/pdf",headers={"Content-Disposition":f'attachment; filename="presentation-{p.id[:8]}.pdf"'})

