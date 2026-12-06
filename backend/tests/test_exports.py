from io import BytesIO
import pytest
from app.export import THEMES, pdf_bytes, pptx_bytes
from PIL import Image


def sample_slides():
    return [
        {"id":"s1","title":"Verified growth","subtitle":"A source-backed example","bullets":["Revenue rose 12%"],"body":"","speaker_notes":"Discuss the verified result.","source_references":["report.pdf · chunk 2"]},
        {"id":"s2","title":"Trend","subtitle":"","bullets":[],"body":"","speaker_notes":"","source_references":[],"chart_data":{"chart_type":"bar","title":"Illustrative trend","labels":["A","B","C"],"series":[{"name":"Example","values":[2,5,4]}],"source_reference":None,"illustrative":True}},
    ]

def sample_images():
    buffer=BytesIO(); Image.new("RGB",(32,32),(40,100,190)).save(buffer,format="PNG")
    return {"asset-one":buffer.getvalue()}


def test_pdf_export_is_readable_and_includes_slides():
    pypdf=pytest.importorskip("pypdf")
    slides=sample_slides();slides[0]["image_asset_id"]="asset-one"
    payload=pdf_bytes("Sample deck",slides,"ocean",sample_images())
    reader=pypdf.PdfReader(BytesIO(payload))
    assert payload.startswith(b"%PDF")
    assert len(reader.pages)==2
    assert "Verified growth" in reader.pages[0].extract_text()
    assert "report.pdf" in reader.pages[0].extract_text()
    assert b"/Subtype /Image" in payload


def test_pptx_export_contains_editable_text_and_chart():
    pptx=pytest.importorskip("pptx")
    slides=sample_slides();slides[0]["image_asset_id"]="asset-one"
    payload=pptx_bytes("Sample deck",slides,"midnight",sample_images())
    assert len(payload)>1000
    deck=pptx.Presentation(BytesIO(payload))
    assert len(deck.slides)==2
    slide_text=" ".join(shape.text for shape in deck.slides[0].shapes if shape.has_text_frame)
    assert "Verified growth" in slide_text and "report.pdf" in slide_text
    assert any(shape.has_chart for shape in deck.slides[1].shapes)
    assert any(shape.shape_type==pptx.enum.shapes.MSO_SHAPE_TYPE.PICTURE for shape in deck.slides[0].shapes)
    assert "verified result" in deck.slides[0].notes_slide.notes_text_frame.text.lower()


def test_all_named_themes_and_slide_layouts_export_as_editable_shapes():
    pptx=pytest.importorskip("pptx")
    layouts=["cover","introduction","section_divider","text_image","two_column","three_column","timeline","process","statistics","bar_chart","pie_chart","line_chart","comparison","case_study","conclusion"]
    slides=[{"id":str(i),"title":layout.replace("_"," ").title(),"layout_type":layout,"body":"A concise supporting explanation.","bullets":["First point","Second point","Third point"],"subtitle":"Context"} for i,layout in enumerate(layouts)]
    payload=pptx_bytes("Template check",slides,"creative_gradient")
    deck=pptx.Presentation(BytesIO(payload))
    assert set(["modern_minimal","corporate_blue","dark_professional","elegant_white","creative_gradient","academic","startup_pitch","technology","luxury","educational"]).issubset(THEMES)
    assert len(deck.slides)==len(layouts)
    assert all(any(shape.has_text_frame and shape.text for shape in slide.shapes) for slide in deck.slides)


def test_slide_design_elements_and_image_attribution_are_editable_and_safe():
    pptx=pytest.importorskip("pptx")
    slide={"id":"design-check","title":"Styled slide","body":"Editable copy","bullets":[],"speaker_notes":"Design test","design":{"font_family":"Georgia","title_size":44,"body_size":22,"text_color":"#112233","background_color":"#F0F0F0"},"elements":[{"type":"text","text":"Added text element"},{"type":"shape","shape":"ellipse","color":"#AA33FF"}],"image_source":{"provider":"Pexels","photographer":"Sample Creator","photo_url":"https://www.pexels.com/photo/sample/"}}
    payload=pptx_bytes("Styled",[slide],"modern_minimal")
    deck=pptx.Presentation(BytesIO(payload)); shapes=deck.slides[0].shapes
    title=next(shape for shape in shapes if shape.has_text_frame and shape.text=="Styled slide")
    assert title.text_frame.paragraphs[0].font.name=="Georgia"
    assert any(shape.has_text_frame and "Added text element" in shape.text for shape in shapes)
    assert any(shape._sp.is_autoshape and shape.auto_shape_type==pptx.enum.shapes.MSO_AUTO_SHAPE_TYPE.OVAL for shape in shapes)
    attribution=next(shape for shape in shapes if shape.has_text_frame and "Sample Creator" in shape.text)
    assert attribution.text_frame.paragraphs[0].runs[0].hyperlink.address=="https://www.pexels.com/photo/sample/"
    assert str(deck.slides[0].background.fill.fore_color.rgb)=="F0F0F0"


def test_table_export_and_uploaded_image_aspect_ratio_are_preserved():
    pptx=pytest.importorskip("pptx")
    slides=[{"id":"table","title":"Editable comparison","table_data":{"rows":[["Feature","A","B"],["Cost","Low","High"]]},"image_asset_id":"asset-one"},{"id":"image","title":"Square photo","body":"Caption","image_asset_id":"asset-one","design":{"image_scale":50}}]
    deck=pptx.Presentation(BytesIO(pptx_bytes("Verification",slides,"paper",sample_images())))
    table=next(shape.table for shape in deck.slides[0].shapes if shape.has_table)
    assert table.cell(0,0).text=="Feature" and table.cell(1,2).text=="High"
    assert any(shape.shape_type==pptx.enum.shapes.MSO_SHAPE_TYPE.PICTURE for shape in deck.slides[0].shapes)
    picture=next(shape for shape in deck.slides[1].shapes if shape.shape_type==pptx.enum.shapes.MSO_SHAPE_TYPE.PICTURE)
    assert abs(picture.width/picture.height-1)<0.02
    assert picture.height<=1.57*914400
    pypdf=pytest.importorskip("pypdf")
    pdf=pypdf.PdfReader(BytesIO(pdf_bytes("Verification",slides,"paper",sample_images())))
    assert len(pdf.pages)==2 and "Feature" in pdf.pages[0].extract_text()


def test_text_formatting_controls_are_reflected_in_editable_powerpoint():
    pptx=pytest.importorskip("pptx")
    slide={"id":"format","title":"Formatted heading","body":"Formatted body","design":{"title_bold":False,"title_italic":True,"title_underline":True,"body_bold":True,"alignment":"center"}}
    deck=pptx.Presentation(BytesIO(pptx_bytes("Formatting",[slide])))
    title=next(shape for shape in deck.slides[0].shapes if shape.has_text_frame and shape.text=="Formatted heading").text_frame.paragraphs[0]
    body=next(shape for shape in deck.slides[0].shapes if shape.has_text_frame and "Formatted body" in shape.text).text_frame.paragraphs[0]
    assert title.font.bold is False and title.font.italic and title.font.underline
    assert body.font.bold and body.alignment==pptx.enum.text.PP_ALIGN.CENTER
    pdf=pdf_bytes("Formatting",[slide])
    assert b"Helvetica-Oblique" in pdf and b"Helvetica-Bold" in pdf


