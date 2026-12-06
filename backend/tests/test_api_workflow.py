"""Service-level journey through the authenticated API handlers using isolated storage."""
import os
import tempfile
import time
from pathlib import Path

import pytest

_test_storage=tempfile.TemporaryDirectory(prefix="gammaai-api-test-")
os.environ["DATABASE_URL"]=f"sqlite:///{(Path(_test_storage.name)/'api.db').as_posix()}"
os.environ["SECRET_KEY"]="isolated-test-secret-7f24a1f58ad11b6f82397388"
os.environ.pop("GEMINI_API_KEY",None)
os.environ.pop("TAVILY_API_KEY",None)
os.environ["EMBEDDING_PROVIDER"]="local_hashing"

from app.main import (initialize_tables,mark_interrupted_jobs,register,ingest_reference,
                      start_generation,generation_status,owned,export_pdf,logout,current_user,
                      store_slide_image,get_slide_image,remove_slide_image,add_slide,reorder_slides,
                      gemini_key_status,save_gemini_key,remove_gemini_key)
from app.database import SessionLocal,engine
from app.models import User, PresentationImage,GenerationJob
from app.schemas import Register,GenerateRequest,ReorderSlides,GeminiKeyInput
from fastapi import HTTPException
from app import rag


class MemoryCollection:
    def __init__(self): self.records={}
    def upsert(self,ids,documents,embeddings,metadatas):
        for values in zip(ids,documents,embeddings,metadatas):
            self.records[values[0]]={"document":values[1],"metadata":values[3]}
    def query(self,query_embeddings,n_results,where):
        clauses=where["$and"]; owner=clauses[0]["user_id"]["$eq"]; selected=clauses[1]["document_id"]["$in"]
        rows=[row for row in self.records.values() if row["metadata"]["user_id"]==owner and row["metadata"]["document_id"] in selected][:n_results]
        return {"documents":[[r["document"] for r in rows]],"metadatas":[[r["metadata"] for r in rows]],"distances":[[0.1 for _ in rows]]}
    def delete(self,where): pass


def test_source_to_deck_job_auth_and_pdf(monkeypatch):
    monkeypatch.delenv("GEMINI_API_KEY",raising=False)
    monkeypatch.delenv("TAVILY_API_KEY",raising=False)
    memory=MemoryCollection(); monkeypatch.setattr(rag,"collection",lambda:memory)
    initialize_tables(); mark_interrupted_jobs()
    db=SessionLocal()
    try:
        owner_result=register(Register(email="owner@example.com",password="strong-test-password",name="Owner"),db)
        other_result=register(Register(email="other@example.com",password="other-test-password",name="Other"),db)
        owner=db.query(User).filter_by(email="owner@example.com").one()
        other=db.query(User).filter_by(email="other@example.com").one()
        document=ingest_reference("pilot.txt",b"The uploaded pilot reduced onboarding time by 18 days.",owner,db)
        assert document["chunks"]==1

        with pytest.raises(HTTPException) as missing_gemini:
            start_generation(GenerateRequest(prompt="Summarize our onboarding pilot outcome",slide_count=4,document_ids=[document["id"]]),owner,db)
        assert missing_gemini.value.status_code==503

        started=start_generation(GenerateRequest(prompt="Summarize our onboarding pilot outcome",slide_count=4,document_ids=[document["id"]],allow_scaffold=True),owner,db)
        job_id=started["job_id"]
        status={}
        for _ in range(200):
            status=generation_status(job_id,owner)
            if status["status"] in {"completed","failed","cancelled"}: break
            time.sleep(.05)
        assert status["status"]=="completed",status
        presentation=owned(db,status["presentation_id"],owner)
        assert len(presentation.slides)==4
        cited=[slide for slide in presentation.slides if slide["source_references"]]
        assert cited and "18 days" in cited[0]["bullets"][0]
        assert "pilot.txt · chunk 1" in cited[0]["source_references"]

        # Each account can save a private encrypted key and use it without a server key.
        saved=save_gemini_key(GeminiKeyInput(api_key="AIzaSyTestOnlyKeyValue_0123456789"),owner,db)
        assert saved=={"configured":True,"last4":"6789"}
        assert owner.gemini_key_encrypted!="AIzaSyTestOnlyKeyValue_0123456789"
        assert gemini_key_status(other)=={"configured":False,"last4":None}
        from app import celery_app
        monkeypatch.setattr(celery_app,"enqueue_generation",lambda _job_id:"celery")
        personal_job=start_generation(GenerateRequest(prompt="A private-key generation check",slide_count=3),owner,db)
        assert personal_job["status"]=="queued"
        queued=db.query(GenerationJob).filter_by(id=personal_job["job_id"]).one(); db.delete(queued); db.commit()
        assert remove_gemini_key(owner,db)=={"configured":False,"last4":None}

        updated=add_slide(presentation.id,owner,db)
        assert len(updated["slides"])==5
        order=[slide["id"] for slide in reversed(updated["slides"])]
        reordered=reorder_slides(presentation.id,ReorderSlides(slide_ids=order),owner,db)
        assert [slide["id"] for slide in reordered["slides"]]==order

        from PIL import Image
        from io import BytesIO
        image_buffer=BytesIO(); Image.new("RGB",(64,64),(55,110,210)).save(image_buffer,format="PNG")
        store_slide_image(presentation.id,presentation.slides[0]["id"],"blue.png",image_buffer.getvalue(),owner,db)
        presentation=db.query(type(presentation)).filter_by(id=presentation.id).one()
        asset_id=presentation.slides[0]["image_asset_id"]
        image_response=get_slide_image(presentation.id,presentation.slides[0]["id"],owner,db)
        assert image_response.media_type=="image/png" and image_response.body[:8]==b"\x89PNG\r\n\x1a\n"
        with Image.open(BytesIO(image_response.body)) as stored_image:
            assert stored_image.size==(64,64),"Image ingestion must preserve the uploaded aspect ratio"
        with pytest.raises(HTTPException) as missing:
            owned(db,presentation.id,other)
        assert missing.value.status_code==404
        with pytest.raises(HTTPException) as hidden_job:
            generation_status(job_id,other)
        assert hidden_job.value.status_code==404

        pdf=export_pdf(presentation.id,owner,db)
        assert pdf.body.startswith(b"%PDF")
        removed=remove_slide_image(presentation.id,presentation.slides[0]["id"],owner,db)
        assert "image_asset_id" not in removed["slides"][0]
        assert db.query(PresentationImage).filter_by(id=asset_id).first() is None
        owner_token=owner_result["access_token"]
        response=logout("Bearer "+owner_token,owner,db)
        assert response.status_code==204
        with pytest.raises(HTTPException) as expired:
            current_user("Bearer "+owner_token,db)
        assert expired.value.status_code==401
    finally:
        db.close(); engine.dispose()
