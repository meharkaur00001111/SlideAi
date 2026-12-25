from io import BytesIO
from textwrap import wrap
import re

THEMES={
    "midnight":("10182A","F8FAFC","818CF8"),"paper":("F7F5F0","172033","D97706"),"ocean":("071F2B","F0FDFA","14B8A6"),
    "modern_minimal":("F4F5F7","20242B","2563EB"),"corporate_blue":("EAF2FB","152D4A","2563EB"),
    "dark_professional":("101318","F5F7FA","38BDF8"),"elegant_white":("FFFFFF","28251F","A67C52"),
    "creative_gradient":("221338","FBF7FF","E879F9"),"academic":("F5F2E9","292720","355E3B"),
    "startup_pitch":("111827","F9FAFB","F97316"),"technology":("061A24","ECFEFF","22D3EE"),
    "luxury":("181512","F5EBDD","C8A96A"),"educational":("F0F7FF","162A43","0EA5E9"),
}

def _safe_hex(value, default):
    color=str(value or default).strip().lstrip("#").upper()
    return color if re.fullmatch(r"[0-9A-F]{6}",color) else default

def _safe_number(value, default, low, high):
    try: number=int(value)
    except (TypeError,ValueError,OverflowError): number=default
    return max(low,min(high,number))

def pptx_bytes(title, slides, theme="midnight", images=None):
    from pptx import Presentation
    from pptx.util import Inches, Pt
    from pptx.dml.color import RGBColor
    from pptx.enum.text import MSO_ANCHOR
    from pptx.enum.text import PP_ALIGN
    from pptx.chart.data import CategoryChartData
    from pptx.enum.chart import XL_CHART_TYPE
    bg,fg,accent=THEMES.get(theme,THEMES["midnight"]); prs=Presentation(); prs.slide_width=Inches(13.333); prs.slide_height=Inches(7.5); layout=prs.slide_layouts[6]
    def add_slide_image(slide,item,design,image_bytes):
        if not image_bytes: return
        from PIL import Image
        with Image.open(BytesIO(image_bytes)) as source_image: source_width,source_height=source_image.size
        image_scale=max(30,min(100,_safe_number(design.get("image_scale"),100,30,100)))/100
        image_y=3.3 if item.get("subtitle") else 2.55
        image_height=2.5 if item.get("subtitle") else 3.12
        scale=min(5.55*image_scale/source_width,image_height*image_scale/source_height)
        placed_width=Inches(source_width*scale); placed_height=Inches(source_height*scale)
        picture=slide.shapes.add_picture(BytesIO(image_bytes),Inches(6.8)+(Inches(5.55)-placed_width)/2,Inches(image_y)+(Inches(image_height)-placed_height)/2,width=placed_width,height=placed_height)
        picture._element._nvXxPr.cNvPr.set("descr",item.get("image_description", "Supporting slide image"))
    def add_editor_elements(slide,item,font_family,body_size,slide_fg,accent):
        for element_index,element in enumerate((item.get("elements") or [])[:4]):
            if element.get("type")=="text" and element.get("text"):
                y=Inches(5.75-element_index*.55); frame=slide.shapes.add_textbox(Inches(.95),y,Inches(10.8),Inches(.42)).text_frame
                p=frame.paragraphs[0]; p.text=str(element.get("text"))[:300]; p.font.name=font_family; p.font.size=Pt(max(12,min(28,body_size))); p.font.color.rgb=RGBColor.from_string(slide_fg)
            elif element.get("type")=="shape":
                shape_type=9 if element.get("shape")=="ellipse" else 1
                shape=slide.shapes.add_shape(shape_type,Inches(11.65),Inches(2.65+element_index*.62),Inches(.45),Inches(.45))
                shape.fill.solid(); shape.fill.fore_color.rgb=RGBColor.from_string(_safe_hex(element.get("color"),accent)); shape.line.fill.background()
    def add_image_attribution(slide,item,accent):
        image_source=item.get("image_source") or {}
        if not image_source: return
        provider=image_source.get("provider")
        label=(f"Photo by {image_source.get('photographer','Pexels contributor')} on Pexels" if provider=="Pexels" else f"Photo by {image_source.get('photographer','Unsplash contributor')} on Unsplash" if provider=="Unsplash" else f"Photo by {image_source.get('photographer','Wikimedia Commons contributor')} on Wikimedia Commons ({image_source.get('license','free license')})" if provider=="Wikimedia Commons" else "AI-generated image")
        attribution=slide.shapes.add_textbox(Inches(.9),Inches(6.52),Inches(10.9),Inches(.25)).text_frame.paragraphs[0]
        if provider=="Unsplash":
            prefix=attribution.add_run(); prefix.text="Photo by "; prefix.font.name="Aptos"; prefix.font.size=Pt(8); prefix.font.color.rgb=RGBColor.from_string(accent)
            photographer=attribution.add_run(); photographer.text=image_source.get("photographer","Unsplash contributor"); photographer.font.name="Aptos"; photographer.font.size=Pt(8); photographer.font.color.rgb=RGBColor.from_string(accent)
            if image_source.get("photographer_url"): photographer.hyperlink.address=image_source["photographer_url"]
            suffix=attribution.add_run(); suffix.text=" on "; suffix.font.name="Aptos"; suffix.font.size=Pt(8); suffix.font.color.rgb=RGBColor.from_string(accent)
            unsplash=attribution.add_run(); unsplash.text="Unsplash"; unsplash.font.name="Aptos"; unsplash.font.size=Pt(8); unsplash.font.color.rgb=RGBColor.from_string(accent)
            if image_source.get("photo_url"): unsplash.hyperlink.address=image_source["photo_url"]
        else:
            run=attribution.add_run(); run.text=label; run.font.name="Aptos"; run.font.size=Pt(8); run.font.color.rgb=RGBColor.from_string(accent)
            attribution_url=image_source.get("photo_url") if provider in {"Pexels", "Wikimedia Commons"} else None
            if attribution_url: run.hyperlink.address=attribution_url
    for i,item in enumerate(slides):
        design=item.get("design") or {}; slide_bg=_safe_hex(design.get("background_color"),bg); slide_fg=_safe_hex(design.get("text_color"),fg)
        title_size=_safe_number(design.get("title_size"),42 if i==0 else 36,22,52)
        body_size=_safe_number(design.get("body_size"),20,12,32)
        font_family=str(design.get("font_family") or "Aptos")[:64]
        slide=prs.slides.add_slide(layout); slide.background.fill.solid(); slide.background.fill.fore_color.rgb=RGBColor.from_string(slide_bg)
        stripe=slide.shapes.add_shape(1,0,0,Inches(.12),prs.slide_height); stripe.fill.solid(); stripe.fill.fore_color.rgb=RGBColor.from_string(accent); stripe.line.fill.background()
        box=slide.shapes.add_textbox(Inches(.9),Inches(.8 if i else 1.55),Inches(11.4),Inches(1.25)); p=box.text_frame.paragraphs[0]; p.text=item.get("title",title); p.font.name=font_family; p.font.size=Pt(title_size); p.font.bold=bool(design.get("title_bold",True)); p.font.italic=bool(design.get("title_italic")); p.font.underline=bool(design.get("title_underline")); p.font.color.rgb=RGBColor.from_string(slide_fg); p.alignment={"left":PP_ALIGN.LEFT,"center":PP_ALIGN.CENTER,"right":PP_ALIGN.RIGHT}.get(design.get("alignment"),PP_ALIGN.LEFT)
        sub=item.get("subtitle","")
        layout_hint=(item.get("layout_type") or item.get("slide_type") or "").lower().replace("-","_")
        if sub and layout_hint not in {"section_divider","section","quote","quotation"}:
            p=slide.shapes.add_textbox(Inches(.9),Inches(2.55),Inches(11),Inches(.65)).text_frame.paragraphs[0]; p.text=sub; p.font.name=font_family; p.font.size=Pt(max(12,min(26,body_size))); p.font.color.rgb=RGBColor.from_string(accent)
        image_bytes=(images or {}).get(item.get("image_asset_id"))
        table_data=item.get("table_data")
        chart_data=item.get("chart_data")
        if table_data and table_data.get("rows"):
            rows=table_data["rows"][:8]; columns=max((len(row) for row in rows),default=0)
            if columns:
                table_width=5.35 if image_bytes else 11.2
                table_y=3.3 if sub else 2.7; table_height=min(3.0 if sub else 3.7,.52*len(rows))
                table=slide.shapes.add_table(len(rows),min(columns,6),Inches(.9),Inches(table_y),Inches(table_width),Inches(table_height)).table
                for row_index,row in enumerate(rows):
                    for col_index,value in enumerate(row[:6]):
                        cell=table.cell(row_index,col_index); cell.text=str(value)[:180]; cell.margin_left=Inches(.08); cell.margin_right=Inches(.08)
                        cell.fill.solid(); cell.fill.fore_color.rgb=RGBColor.from_string(accent if row_index==0 else slide_bg)
                        for paragraph in cell.text_frame.paragraphs:
                            paragraph.font.name=font_family; paragraph.font.size=Pt(14 if row_index==0 else 12); paragraph.font.bold=(row_index==0); paragraph.font.color.rgb=RGBColor.from_string("FFFFFF" if row_index==0 else slide_fg)
                add_slide_image(slide,item,design,image_bytes); add_editor_elements(slide,item,font_family,body_size,slide_fg,accent); add_image_attribution(slide,item,accent)
        elif chart_data:
            chart_values=CategoryChartData(); chart_values.categories=chart_data["labels"]
            for series in chart_data["series"]: chart_values.add_series(series["name"],series["values"])
            chart_type={"bar":XL_CHART_TYPE.COLUMN_CLUSTERED,"line":XL_CHART_TYPE.LINE,"pie":XL_CHART_TYPE.PIE}.get(chart_data.get("chart_type"),XL_CHART_TYPE.COLUMN_CLUSTERED)
            chart_width=5.35 if image_bytes else 11.2; chart_y=3.3 if sub else 2.6; chart_height=3.0 if sub else 3.8
            chart=slide.shapes.add_chart(chart_type,Inches(.9),Inches(chart_y),Inches(chart_width),Inches(chart_height),chart_values).chart
            chart.has_title=True; chart.chart_title.text_frame.text=chart_data["title"]
            chart.has_legend=len(chart_data["series"])>1
            if chart_data.get("illustrative"):
                p=slide.shapes.add_textbox(Inches(.9),Inches(6.45),Inches(10.8),Inches(.24)).text_frame.paragraphs[0]
                p.text="Illustrative data"; p.font.size=Pt(9); p.font.italic=True; p.font.color.rgb=RGBColor.from_string(accent)
            add_slide_image(slide,item,design,image_bytes); add_editor_elements(slide,item,font_family,body_size,slide_fg,accent); add_image_attribution(slide,item,accent)
        else:
            lines=item.get("bullets") or ([item.get("body","")] if item.get("body") else [])
            layout_name=(item.get("layout_type") or item.get("slide_type") or "content").lower().replace("-","_")
            if image_bytes and layout_name in {"section_divider","section","quote","quotation","two_column","comparison","case_study","three_column","timeline","process","statistics","stats","conclusion","thank_you","thanks"}:
                layout_name="text_image"
            if layout_name in {"section_divider","section"}:
                number=slide.shapes.add_textbox(Inches(.95),Inches(2.05),Inches(1.1),Inches(1.2)).text_frame.paragraphs[0]
                number.text=f"{i+1:02d}"; number.font.name="Aptos Display"; number.font.size=Pt(56); number.font.bold=True; number.font.color.rgb=RGBColor.from_string(accent)
                title_box=slide.shapes.add_textbox(Inches(2.2),Inches(2.2),Inches(9.9),Inches(1.4)).text_frame.paragraphs[0]
                title_box.text=item.get("title",title); title_box.font.name="Aptos Display"; title_box.font.size=Pt(36); title_box.font.bold=True; title_box.font.color.rgb=RGBColor.from_string(slide_fg)
                if item.get("subtitle"):
                    sub=slide.shapes.add_textbox(Inches(2.2),Inches(3.8),Inches(9.3),Inches(.8)).text_frame.paragraphs[0]; sub.text=item["subtitle"]; sub.font.size=Pt(18); sub.font.color.rgb=RGBColor.from_string(accent)
            elif layout_name in {"quote","quotation"}:
                quote=(item.get("body") or (lines[0] if lines else ""))
                quote_y=3.3 if sub else 2.3; quote_height=2.0 if sub else 2.4
                box=slide.shapes.add_textbox(Inches(1.2),Inches(quote_y),Inches(10.8),Inches(quote_height)).text_frame; box.word_wrap=True
                p=box.paragraphs[0]; p.text=f"“{quote}”"; p.font.name="Georgia"; p.font.size=Pt(30); p.font.italic=True; p.font.color.rgb=RGBColor.from_string(slide_fg)
                if item.get("subtitle"):
                    p=slide.shapes.add_textbox(Inches(1.3),Inches(5.45 if sub else 5.05),Inches(9.8),Inches(.5)).text_frame.paragraphs[0]; p.text="— "+item["subtitle"]; p.font.size=Pt(16); p.font.color.rgb=RGBColor.from_string(accent)
            elif layout_name in {"two_column","comparison","case_study"}:
                left=lines[::2] if len(lines)>1 else lines; right=lines[1::2]
                for col,items in enumerate((left,right)):
                    x=.9+col*5.75
                    card_y=3.2 if sub else 2.65; card_height=3.05 if sub else 3.65
                    card=slide.shapes.add_shape(1,Inches(x),Inches(card_y),Inches(5.35),Inches(card_height)); card.fill.solid(); card.fill.fore_color.rgb=RGBColor.from_string("18243A" if bg in {"10182A","071F2B","061A24"} else "FFFFFF"); card.line.color.rgb=RGBColor.from_string(accent)
                    frame=slide.shapes.add_textbox(Inches(x+.25),Inches(card_y+.25),Inches(4.85),Inches(card_height-.5)).text_frame; frame.word_wrap=True
                    for n,line in enumerate(items[:5]):
                        p=frame.paragraphs[0] if n==0 else frame.add_paragraph(); p.text="• "+str(line); p.font.name=font_family; p.font.size=Pt(max(12,min(28,body_size))); p.font.color.rgb=RGBColor.from_string(slide_fg); p.space_after=Pt(16)
            elif layout_name=="three_column":
                for col,items in enumerate((lines[::3],lines[1::3],lines[2::3])):
                    x=.85+col*3.85
                    shape_y=3.15 if sub else 2.8; shape_height=2.85 if sub else 3.25
                    shape=slide.shapes.add_shape(1,Inches(x),Inches(shape_y),Inches(3.5),Inches(shape_height)); shape.fill.solid(); shape.fill.fore_color.rgb=RGBColor.from_string(accent if col==0 else bg); shape.fill.transparency=82 if col==0 else 0; shape.line.color.rgb=RGBColor.from_string(accent)
                    frame=slide.shapes.add_textbox(Inches(x+.18),Inches(shape_y+.25),Inches(3.14),Inches(shape_height-.45)).text_frame; frame.word_wrap=True
                    for n,line in enumerate(items[:3]):
                        p=frame.paragraphs[0] if n==0 else frame.add_paragraph(); p.text=str(line); p.font.name=font_family; p.font.size=Pt(max(12,min(26,body_size-2))); p.font.color.rgb=RGBColor.from_string(slide_fg); p.space_after=Pt(14)
            elif layout_name in {"timeline","process"}:
                steps=lines[:5]
                for step,line in enumerate(steps):
                    x=.95+step*2.45
                    marker_y=3.35 if sub else 3.0; frame_y=marker_y+.35; frame_height=2.1 if sub else 2.45
                    marker=slide.shapes.add_shape(1,Inches(x),Inches(marker_y),Inches(1.65),Inches(.16)); marker.fill.solid(); marker.fill.fore_color.rgb=RGBColor.from_string(accent); marker.line.fill.background()
                    frame=slide.shapes.add_textbox(Inches(x),Inches(frame_y),Inches(2.05),Inches(frame_height)).text_frame; frame.word_wrap=True
                    p=frame.paragraphs[0]; p.text=f"{step+1:02d}"; p.font.size=Pt(24); p.font.bold=True; p.font.color.rgb=RGBColor.from_string(accent)
                    p=frame.add_paragraph(); p.text=str(line); p.font.size=Pt(max(12,min(26,body_size-2))); p.font.color.rgb=RGBColor.from_string(slide_fg)
            elif layout_name in {"statistics","stats"}:
                for card_index,line in enumerate(lines[:4]):
                    x=1.0+(card_index%2)*5.7; y=(3.3 if sub else 2.7)+(card_index//2)*1.55
                    shape=slide.shapes.add_shape(1,Inches(x),Inches(y),Inches(5.15),Inches(1.25)); shape.fill.solid(); shape.fill.fore_color.rgb=RGBColor.from_string(accent); shape.fill.transparency=84; shape.line.color.rgb=RGBColor.from_string(accent)
                    p=slide.shapes.add_textbox(Inches(x+.25),Inches(y+.2),Inches(4.65),Inches(.95)).text_frame.paragraphs[0]; p.text=str(line); p.font.size=Pt(19); p.font.bold=True; p.font.color.rgb=RGBColor.from_string(slide_fg)
            elif layout_name in {"conclusion","thank_you","thanks"}:
                frame_y=3.3 if sub else 2.4; frame_height=2.0 if sub else 2.5
                frame=slide.shapes.add_textbox(Inches(1.1),Inches(frame_y),Inches(11),Inches(frame_height)).text_frame; frame.word_wrap=True
                p=frame.paragraphs[0]; p.text=item.get("body") or "Thank you"; p.font.name=font_family; p.font.size=Pt(32); p.font.color.rgb=RGBColor.from_string(slide_fg)
                for line in lines[:3]:
                    p=frame.add_paragraph(); p.text="• "+str(line); p.font.size=Pt(17); p.font.color.rgb=RGBColor.from_string(accent)
            else:
                text_width=5.4 if image_bytes else 11.2
                body_y=3.45 if i==0 else 3.3 if sub else 2.5
                body_height=2.85 if i==0 or sub else 3.8
                body=slide.shapes.add_textbox(Inches(.9),Inches(body_y),Inches(text_width),Inches(body_height)).text_frame; body.clear(); body.word_wrap=True; body.vertical_anchor=MSO_ANCHOR.TOP
                for n,line in enumerate(lines[:6]):
                    p=body.paragraphs[0] if n==0 else body.add_paragraph(); p.text="• "+str(line); p.font.name=font_family; p.font.size=Pt(max(12,min(30,body_size))); p.font.bold=bool(design.get("body_bold")); p.font.italic=bool(design.get("body_italic")); p.font.underline=bool(design.get("body_underline")); p.font.color.rgb=RGBColor.from_string(slide_fg); p.alignment={"left":PP_ALIGN.LEFT,"center":PP_ALIGN.CENTER,"right":PP_ALIGN.RIGHT}.get(design.get("alignment"),PP_ALIGN.LEFT); p.space_after=Pt(18)
            add_slide_image(slide,item,design,image_bytes); add_editor_elements(slide,item,font_family,body_size,slide_fg,accent); add_image_attribution(slide,item,accent)
        if item.get("speaker_notes"): slide.notes_slide.notes_text_frame.text=item["speaker_notes"]
        sources=item.get("source_references",[])
        if sources:
            source_box=slide.shapes.add_textbox(Inches(.9),Inches(6.85),Inches(10.9),Inches(.3))
            p=source_box.text_frame.paragraphs[0]; p.text="Sources: "+"; ".join(sources)[:240]; p.font.name=font_family; p.font.size=Pt(9); p.font.color.rgb=RGBColor.from_string(accent)
    out=BytesIO(); prs.save(out); return out.getvalue()

def pdf_bytes(title, slides, theme="midnight", images=None):
    from reportlab.pdfgen import canvas
    from reportlab.lib.pagesizes import landscape, letter
    from reportlab.lib.colors import HexColor
    bg,fg,accent=THEMES.get(theme,THEMES["midnight"])
    output=BytesIO(); page=landscape(letter); c=canvas.Canvas(output,pagesize=page); width,height=page
    for slide_index,item in enumerate(slides):
        design=item.get("design") or {}; slide_bg=_safe_hex(design.get("background_color"),bg); slide_fg=_safe_hex(design.get("text_color"),fg)
        title_size=_safe_number(design.get("title_size"),25,16,42); body_size=_safe_number(design.get("body_size"),15,10,24)
        c.setFillColor(HexColor("#"+slide_bg)); c.rect(0,0,width,height,fill=1,stroke=0)
        c.setFillColor(HexColor("#"+accent)); c.rect(0,0,8,height,fill=1,stroke=0)
        c.setFillColor(HexColor("#"+slide_fg))
        title_font="Helvetica-BoldOblique" if design.get("title_bold",True) and design.get("title_italic") else "Helvetica-Oblique" if design.get("title_italic") else "Helvetica-Bold" if design.get("title_bold",True) else "Helvetica"
        c.setFont(title_font,title_size)
        title_align=design.get("alignment","left")
        for i,line in enumerate(wrap(item.get("title",title),55)[:2]):
            y=height-58-(i*30)
            if title_align=="center": c.drawCentredString(width/2,y,line)
            elif title_align=="right": c.drawRightString(width-48,y,line)
            else: c.drawString(48,y,line)
        chart=item.get("chart_data")
        table_data=item.get("table_data")
        if table_data and table_data.get("rows"):
            rows=table_data["rows"][:8]; col_count=max((len(row) for row in rows),default=0); cell_w=min((width-96)/max(col_count,1),(width*.48)/max(col_count,1) if (images or {}).get(item.get("image_asset_id")) else 180); cell_h=30; top=height-145
            c.setFont("Helvetica",10)
            for ri,row in enumerate(rows):
                for ci,value in enumerate(row[:6]):
                    x=48+ci*cell_w; y=top-(ri+1)*cell_h
                    c.setFillColor(HexColor("#"+(accent if ri==0 else slide_bg))); c.rect(x,y,cell_w,cell_h,fill=1,stroke=1)
                    c.setFillColor(HexColor("#FFFFFF" if ri==0 else "#"+slide_fg)); c.drawString(x+5,y+10,str(value)[:32])
        elif chart:
            values=chart["series"][0]["values"]; labels=chart["labels"]; maxv=max([abs(v) for v in values]+[1]); base_y=112; graph_top=height-160; graph_h=graph_top-base_y; step=width*.78/len(values)
            c.setFont("Helvetica-Bold",14); c.drawString(48,graph_top+25,chart["title"][:70])
            for i,value in enumerate(values):
                x=65+i*step+step*.18; bar_h=max(2,abs(value)/maxv*graph_h)
                c.setFillColor(HexColor("#"+accent)); c.rect(x,base_y,step*.56,bar_h,fill=1,stroke=0)
            c.setFillColor(HexColor("#"+slide_fg)); c.setFont("Helvetica",9); c.drawCentredString(x+step*.28,base_y-16,labels[i][:18]); c.drawCentredString(x+step*.28,base_y+bar_h+6,str(value))
            if chart.get("illustrative"):
                c.setFillColor(HexColor("#"+accent)); c.setFont("Helvetica-Oblique",9); c.drawString(48,72,"Illustrative data")
        elif (images or {}).get(item.get("image_asset_id")):
            image_bytes=images[item["image_asset_id"]]
            from reportlab.lib.utils import ImageReader
            image=ImageReader(BytesIO(image_bytes))
            image_scale=max(30,min(100,_safe_number(design.get("image_scale"),100,30,100)))/100
            box_w=width*.40*image_scale; box_h=height*.52*image_scale
            c.drawImage(image,width*.74-box_w/2,145+(height*.52-box_h)/2,box_w,box_h,preserveAspectRatio=True,anchor="c",mask="auto")
            body_font="Helvetica-BoldOblique" if design.get("body_bold") and design.get("body_italic") else "Helvetica-Oblique" if design.get("body_italic") else "Helvetica-Bold" if design.get("body_bold") else "Helvetica"; c.setFillColor(HexColor("#"+slide_fg)); c.setFont(body_font,body_size); y=height-125
            for text in (item.get("bullets") or [item.get("body","")])[:5]:
                for line in wrap(str(text),50)[:2]: c.drawString(58,y,"• "+line); y-=22
        else:
            body_font="Helvetica-BoldOblique" if design.get("body_bold") and design.get("body_italic") else "Helvetica-Oblique" if design.get("body_italic") else "Helvetica-Bold" if design.get("body_bold") else "Helvetica"; c.setFillColor(HexColor("#"+slide_fg)); c.setFont(body_font,body_size); y=height-125
            lines=item.get("bullets") or ([item.get("body","")] if item.get("body") else [])
            for text in lines[:6]:
                for subline in wrap(str(text),95)[:3]:
                    c.drawString(58,y,"• "+subline); y-=22
                y-=7
        for element_index,element in enumerate((item.get("elements") or [])[:4]):
            y=height-400-element_index*26
            if element.get("type")=="text" and element.get("text"):
                c.setFillColor(HexColor("#"+slide_fg)); c.setFont("Helvetica",body_size); c.drawString(58,y,str(element["text"])[:120])
            elif element.get("type")=="shape":
                c.setFillColor(HexColor("#"+_safe_hex(element.get("color"),accent)))
                if element.get("shape")=="ellipse": c.circle(width-65,y,14,fill=1,stroke=0)
                else: c.rect(width-80,y-10,28,20,fill=1,stroke=0)
        sources=item.get("source_references",[])
        if sources:
            c.setFillColor(HexColor("#"+accent)); c.setFont("Helvetica",8); c.drawString(48,48,("Sources: "+"; ".join(sources))[:145])
        image_source=item.get("image_source") or {}
        if image_source:
            provider=image_source.get("provider")
            label=(f"Photo by {image_source.get('photographer','Pexels contributor')} on Pexels" if provider=="Pexels" else f"Photo by {image_source.get('photographer','Unsplash contributor')} on Unsplash" if provider=="Unsplash" else f"Photo by {image_source.get('photographer','Wikimedia Commons contributor')} on Wikimedia Commons ({image_source.get('license','free license')})" if provider=="Wikimedia Commons" else "AI-generated image")
            c.setFillColor(HexColor("#"+accent)); c.setFont("Helvetica",8); c.drawString(48,36,label[:110])
            if provider=="Unsplash":
                from reportlab.pdfbase.pdfmetrics import stringWidth
                name=image_source.get("photographer","Unsplash contributor")[:80]
                name_x=48+stringWidth("Photo by ","Helvetica",8)
                if image_source.get("photographer_url"): c.linkURL(image_source["photographer_url"],(name_x,32,name_x+stringWidth(name,"Helvetica",8),44),relative=0)
                unsplash_x=name_x+stringWidth(name+" on ","Helvetica",8)
                if image_source.get("photo_url"): c.linkURL(image_source["photo_url"],(unsplash_x,32,unsplash_x+stringWidth("Unsplash","Helvetica",8),44),relative=0)
            elif provider in {"Pexels", "Wikimedia Commons"} and image_source.get("photo_url"):
                c.linkURL(image_source["photo_url"],(48,32,48+min(500,len(label)*5),44),relative=0)
        c.setFillColor(HexColor("#"+fg)); c.setFont("Helvetica",8); c.drawRightString(width-32,26,f"{slide_index+1:02d} / {len(slides):02d}")
        c.showPage()
    c.save(); return output.getvalue()

