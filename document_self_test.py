"""Hidden native integration checks for the document workspace."""
import hashlib
import json
import time
from languages import LANGUAGES

def _wait(root, pane):
    limit=time.monotonic()+100
    while pane.busy and time.monotonic()<limit:
        root.update()
        time.sleep(.015)
    assert not pane.busy, "GUI job timeout"
    root.update()
    assert not pane.error, pane.error

def document_self_test(root, basic, doc, deck, fixtures, output):
    root.withdraw()
    doc._viewport=lambda: (440, 360)
    hashes={f.name:hashlib.sha256(f.read_bytes()).hexdigest() for f in fixtures.iterdir() if f.is_file()}
    checks={}
    assert len(deck.tabs())==2 and deck.index(deck.select())==0
    basic.left.insert("1.0","METIS_BASIC_RETAINS_INPUT")
    deck.select(1)
    doc.source.set(LANGUAGES["ko"])
    calls=[]
    original_image, original_translate=doc.pipeline.process_image,doc.pipeline.translate
    def image(*args,**kwargs):
        result=original_image(*args,**kwargs)
        calls.append(("ocr",args[0].size,result["text"]))
        return result
    def translate(text,direction):
        calls.append(("translation",direction,text))
        return original_translate(text,direction)
    doc.pipeline.process_image=image
    doc.pipeline.translate=translate
    pdf=next(fixtures.glob("*.pdf"))
    doc.load(pdf)
    _wait(root, doc)
    assert doc.photo and doc.document.count==2 and doc.index==0
    assert "Selectable heading" in doc._get(doc.original)
    assert not calls
    doc.extract_button.invoke()
    _wait(root, doc)
    mixed=doc._get(doc.original)
    assert "Selectable heading" in mixed and mixed.count("어떻게 지내세요?")==1, (mixed,calls)
    assert len(calls)==1 and calls[0][0]=="ocr"
    checks["pdf_mixed"]=mixed
    doc.navigate(1)
    _wait(root, doc)
    assert not doc.page.text and not doc.page.ocr_images
    doc.extract_button.invoke()
    _wait(root, doc)
    assert doc._get(doc.original).strip() and len(calls)>=2 and calls[-1][0]=="ocr", calls
    checks["pdf_scanned"]=doc._get(doc.original)
    ocr_calls=len(calls)
    doc.navigate(-1)
    _wait(root, doc)
    assert doc._get(doc.original)==mixed
    doc.source.set(LANGUAGES["en"])
    doc.original.delete("1.0","end")
    doc.original.insert("1.0","The file has been saved. METIS_DOCUMENT_EDIT_56927")
    root.update()
    doc.translate_button.invoke()
    _wait(root, doc)
    saved=doc._get(doc.original)
    translated=doc._get(doc.translated)
    assert translated and calls[-1]==("translation","en-zh",saved), (translated,calls)
    assert sum(x[0]=="ocr" for x in calls)==ocr_calls, calls
    checks["edit_translates_without_ocr"]=True
    deck.select(0)
    assert basic.left.get("1.0","end-1c")=="METIS_BASIC_RETAINS_INPUT"
    deck.select(1)
    assert doc._get(doc.original)==saved and doc._get(doc.translated)==translated
    doc.navigate(1)
    _wait(root, doc)
    doc.navigate(-1)
    _wait(root, doc)
    assert doc._get(doc.original)==saved and doc._get(doc.translated)==translated
    checks["mode_and_page_state_retained"]=True
    before=len(calls)
    doc._changed_language(None)
    assert not doc._get(doc.translated)
    for ext in ("docx","pptx","md"):
        path=next(fixtures.glob("*."+ext))
        doc.load(path)
        _wait(root, doc)
        text=doc._get(doc.original)
        assert isinstance(text,str) and text.strip() and doc.photo.width()>10, ext
        if ext=="docx":
            assert doc.page.ocr_images and "日本語の見出し" in text and "table cell" in text
        elif ext=="pptx":
            assert "Slide 2" in text and doc.page.ocr_images
            doc.navigate(1)
            _wait(root, doc)
            assert "Slide 1" in doc._get(doc.original)
        if ext=="md":
            assert "Bonjour exemple" in text and "hello()" in text
        checks[ext]=text
    assert len(calls)==before
    # Size the virtual viewport explicitly while the application stays hidden.
    assert not hasattr(basic, "open_button")
    assert root.bind_class("Text", "<<Paste>>")
    basic.screen_button.winfo_exists()
    checks["basic_manual_paste_screen_only"] = True

    png=next(fixtures.glob("*.png"))
    doc.source.set(LANGUAGES["en"])
    doc.load(png)
    _wait(root, doc)
    assert doc.page.text=="" and doc.photo is not None and doc.fit_mode
    doc.extract_button.invoke()
    _wait(root, doc)
    assert "PHOTO-01" in doc._get(doc.original), doc._get(doc.original)
    checks["image_document_ocr"] = True

    doc._viewport=lambda: (440, 360)
    doc.fit()
    actual=doc.zoom
    assert doc.fit_mode and actual<=1.0 and "适合" in doc.zoom_label.get()
    doc.set_zoom(1.9)
    root.update()
    doc.canvas.xview_moveto(.24)
    doc.canvas.yview_moveto(.22)
    root.update()
    class Pointer:
        delta=120
        x=115
        y=93
    pointer=Pointer()
    xy=doc._point(pointer)
    doc._wheel_zoom(pointer)
    root.update()
    new_xy=doc._point(pointer)
    assert max(abs(a-b) for a,b in zip(xy,new_xy)) <= 2, (xy,new_xy,doc.origin,doc.scaled)
    assert doc.zoom>1.9 and not doc.fit_mode
    ratio=doc.zoom
    pointer.delta=-120
    before_scroll=doc.canvas.yview()[0]
    doc._wheel(pointer)
    root.update()
    assert doc.canvas.yview()[0] > before_scroll and doc.zoom==ratio
    pointer.delta=-120
    before_horizontal=doc.canvas.xview()[0]
    doc._wheel_horizontal(pointer)
    root.update()
    assert doc.canvas.xview()[0] > before_horizontal and doc.zoom==ratio
    doc._slider("300")
    root.update()
    assert doc.zoom==3.0 and doc.zoom_label.get()=="300%"
    assert doc.photo.width()<=444 and doc.photo.height()<=364
    image_width,image_height=doc.page.image.size
    crop=(12,16,image_width-12,image_height-16)
    def pointer_for(x,y):
        p=Pointer()
        p.x=doc.origin[0] + x*doc.scaled[0]/image_width - doc.canvas.canvasx(0)
        p.y=doc.origin[1] + y*doc.scaled[1]/image_height - doc.canvas.canvasy(0)
        return p
    doc._press(pointer_for(*crop[:2]))
    doc._release(pointer_for(*crop[2:]))
    assert doc.crop==crop, (doc.crop,crop)
    doc.set_zoom(3.6)
    root.update()
    assert doc.crop==crop and doc.selections[doc.index]==crop
    doc.fit()
    root.update()
    assert abs(doc.zoom-actual)<1e-7 and doc.crop==crop
    doc.crop_button.invoke()
    _wait(root, doc)
    assert calls[-1][0]=="ocr" and calls[-1][1]==(crop[2]-crop[0],crop[3]-crop[1]),calls[-1]
    checks["viewport_zoom_and_original_crop"] = True

    txt=next(fixtures.glob("*.txt"))
    doc.load(txt)
    _wait(root, doc)
    assert doc._get(doc.original)==txt.read_text(encoding="utf-8-sig")
    assert doc.fit_mode and doc.crop is None
    checks["txt_native_text"] = True

    doc.pipeline.process_image,doc.pipeline.translate=original_image,original_translate
    assert hashes=={f.name:hashlib.sha256(f.read_bytes()).hexdigest() for f in fixtures.iterdir() if f.is_file()}
    output.write_text(json.dumps(checks,ensure_ascii=False,indent=2),encoding="utf-8")
    print(json.dumps(checks,ensure_ascii=True))
