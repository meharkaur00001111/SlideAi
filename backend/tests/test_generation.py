import pytest
from app.generation import generate, GenerationCancelled, workflow
from app.schemas import GenerateRequest, Slide
from app import rag
from app.rag import embed_text, split_text
from app.schemas import ChartData


def test_local_scaffold_has_requested_count_and_editable_fields(monkeypatch):
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    events=[]
    slides, progress = generate(GenerateRequest(prompt="A guide to safe urban cycling", slide_count=5, audience="New riders"),on_progress=events.append)
    assert len(slides) == 5
    assert all(Slide.model_validate(slide) for slide in slides)
    assert any(step.startswith("Prompt analyzed locally") for step in progress)
    assert "Quality checks passed" in progress
    assert "scaffold" in slides[0]["subtitle"].lower()
    assert {"prompt_analyzer","outline_agent","research_agent","content_agent","visual_design_agent","quality_agent","revision_agent"}.issubset(set(workflow.nodes))
    assert "Checking presentation quality" in events


def test_workflow_observes_cancellation_between_nodes(monkeypatch):
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    cancelled={"value":False}
    def progress(_): cancelled["value"]=True
    with pytest.raises(GenerationCancelled):
        generate(GenerateRequest(prompt="A guide to safe urban cycling",slide_count=4),on_progress=progress,cancelled=lambda:cancelled["value"])


def test_generation_rejects_too_short_prompt():
    try:
        GenerateRequest(prompt="short")
    except ValueError:
        return
    raise AssertionError("Short prompts should fail request validation")


def test_offline_retrieved_passage_is_cited_from_its_actual_source(monkeypatch):
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    passage = {"filename": "strategy.txt", "document_id": "doc-1", "chunk": 2, "text": "The pilot cut onboarding time by 18 days."}
    slides, _ = generate(GenerateRequest(prompt="Summarize our onboarding pilot", slide_count=4, document_ids=["doc-1"]), context=[passage])
    evidence_slide = next(slide for slide in slides if slide["source_references"])
    assert "18 days" in evidence_slide["bullets"][0]
    assert evidence_slide["source_references"] == ["strategy.txt · chunk 3"]


def test_local_vector_embedding_and_chunking_are_deterministic():
    phrase = "Deploy careful models with human review"
    assert len(embed_text(phrase)) == 384
    assert embed_text(phrase) == embed_text(phrase)
    chunks = split_text(("This sentence supports safe review. " * 100).strip(), size=220, overlap=30)
    assert len(chunks) > 5
    assert all(chunks)


def test_requested_research_without_provider_is_reported_honestly(monkeypatch):
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.delenv("TAVILY_API_KEY", raising=False)
    _, progress = generate(GenerateRequest(prompt="Describe current climate adaptation plans", slide_count=4, web_research=True))
    assert any("TAVILY_API_KEY is not configured" in line for line in progress)


def test_chart_requires_series_values_to_match_categories():
    with pytest.raises(ValueError):
        ChartData(title="Trend", labels=["A", "B"], series=[{"name":"S","values":[1]}])


def test_chroma_index_and_query_are_scoped_to_owner_and_document(monkeypatch):
    class FakeCollection:
        def upsert(self, **kwargs): self.upsert_args=kwargs
        def query(self, **kwargs):
            self.query_args=kwargs
            return {"documents":[["Relevant passage"]],"metadatas":[[{"filename":"owned.txt","document_id":"doc-a","chunk":0}]],"distances":[[0.1]]}
        def delete(self, **kwargs): self.delete_args=kwargs
    fake=FakeCollection(); monkeypatch.setattr(rag,"collection",lambda:fake)
    count=rag.index_document("user-a","doc-a","owned.txt","Important context. "*120)
    assert count>1
    assert all(meta["user_id"]=="user-a" and meta["document_id"]=="doc-a" for meta in fake.upsert_args["metadatas"])
    matches=rag.retrieve("user-a",["doc-a"],"Important context")
    assert matches[0]["filename"]=="owned.txt"
    assert fake.query_args["where"]["$and"][0]["user_id"]["$eq"]=="user-a"
    assert fake.query_args["where"]["$and"][1]["document_id"]["$in"]==["doc-a"]
