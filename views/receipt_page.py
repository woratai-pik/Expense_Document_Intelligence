"""หน้าเอกสาร 1 ใบแบบ side-by-side: ซ้ายภาพต้นฉบับ ขวาข้อมูลที่ AI อ่าน + ผลตรวจรายกฎ + การดำเนินการตามบทบาท"""
import html
import io
import os

import streamlit as st

import ui
from edi import db, service

ss = st.session_state
ACTION_TH = {"upload": "อัปโหลดและให้ AI อ่าน", "extraction_failed": "AI อ่านไม่สำเร็จ", "edit_field": "แก้ค่า",
             "edit_claim": "แก้ข้อมูลการเบิก", "submit": "ส่งเบิก (ล็อก)", "start_review": "ฝ่ายบัญชีรับเข้าตรวจ",
             "approve": "อนุมัติ", "reject": "ไม่อนุมัติ", "return": "ส่งกลับให้แก้ไข", "comment": "ความคิดเห็น",
             "delete_draft": "ลบฉบับร่าง"}


def _image(r):
    p = r.get("file_path")
    if not p or not os.path.exists(p):
        st.warning("ไม่พบไฟล์ต้นฉบับ")
        return
    data = open(p, "rb").read()
    rot = ss.setdefault(f"rot-{r['id']}", 0)
    from PIL import Image
    if p.lower().endswith(".pdf"):
        import pymupdf
        with pymupdf.open(p) as d:
            img = Image.open(io.BytesIO(d[0].get_pixmap(dpi=150).tobytes("png")))
            pages = d.page_count
        if pages > 1:
            st.caption(f"PDF {pages} หน้า — แสดงหน้าแรก (ดาวน์โหลดเพื่อดูทั้งไฟล์)")
    else:
        from PIL import ImageOps
        img = ImageOps.exif_transpose(Image.open(io.BytesIO(data)))
    if rot:
        img = img.rotate(-rot, expand=True)
    zoom = st.slider("ซูม", 50, 200, 100, 10, key=f"zoom-{r['id']}", format="%d%%")
    a, b = st.columns(2)
    if a.button("หมุน 90°", key=f"rotb-{r['id']}", icon=":material/rotate_right:", width="stretch"):
        ss[f"rot-{r['id']}"] = (rot + 90) % 360
        st.rerun()
    b.download_button("ดาวน์โหลดต้นฉบับ", data, file_name=r["filename"], key=f"dl-{r['id']}", icon=":material/download:", width="stretch")
    if zoom == 100:
        st.image(img, width="stretch")
    else:
        st.image(img, width=int(560 * zoom / 100))


def _rules(r):
    st.markdown(f"**ผลตรวจของระบบ:** {ui.result_chip(r['ai_status'] or 'REVIEW')} &nbsp; "
                f"<span style='color:#5B6678;font-size:.85rem'>ระบบคัดแยกเท่านั้น ฝ่ายบัญชีเป็นผู้ตัดสิน</span>", unsafe_allow_html=True)
    rows = "".join(f'<div class="rule-row"><span class="code">{x["code"]}</span><span style="min-width:150px">{ui.result_chip(x["status"])}</span>'
                   f'<span class="msg"><b>{html.escape(x["name"].split(" ", 1)[-1])}</b><br>{html.escape(x["message"])}</span></div>'
                   for x in r["rules"])
    st.markdown(rows or "ยังไม่มีผลตรวจ", unsafe_allow_html=True)
    dup = r.get("dup") or {}
    if dup.get("level") not in (None, "none"):
        c = db.connect()
        m = c.execute("SELECT code, status FROM receipts WHERE id=?", (dup.get("match_receipt_id"),)).fetchone()
        c.close()
        if m:
            st.warning(f"อาจซ้ำกับรายการเดิม **{m['code']}** ({db.STATUS_TH[m['status']]}) — {dup.get('reason')}")


def _timeline(c, r):
    for e in db.history(c, r["id"]):
        if e["action"] == "edit_field":
            txt = f"แก้ **{service.FIELD_LABELS.get(e['field'], e['field'])}**: `{e['old_value']}` → `{e['new_value']}`"
        elif e["action"] == "edit_claim":
            txt = f"แก้ {e['field']}: `{e['old_value']}` → `{e['new_value']}`"
        else:
            txt = ACTION_TH.get(e["action"], e["action"]) + (f" — {e['note']}" if e["note"] else "")
        st.markdown(f"<span style='color:#5B6678;font-size:.82rem'>{e['ts']} · {html.escape(e['actor'])}</span><br>{txt}",
                    unsafe_allow_html=True)


def _pick(user):
    c = db.connect()
    if user["role"] == "employee":
        rows = db.list_receipts(c, user_id=user["id"])
    else:
        rows = db.list_receipts(c, statuses=["SUBMITTED", "REVIEWING", "APPROVED", "REJECTED", "NEED_CORRECTION"])
    c.close()
    if not rows:
        st.info("ยังไม่มีเอกสาร")
        return None
    opts = {r["id"]: f"{r['code']} · {r['values'].get('seller_name') or r['filename']} · {db.STATUS_TH[r['status']]}" for r in rows}
    return st.selectbox("เลือกเอกสาร", list(opts), format_func=opts.get)


def render():
    user = ss["user"]
    ui.setup("ตรวจเอกสาร: ภาพต้นฉบับคู่กับข้อมูลที่ AI อ่าน")
    rid = ss.get("open_id") or _pick(user)
    if not rid:
        return
    c = db.connect()
    r = db.get_receipt(c, rid)
    if not r or (user["role"] == "employee" and r["user_id"] != user["id"]) or (user["role"] != "employee" and r["status"] == "DRAFT"):
        st.error("ไม่พบเอกสาร หรือไม่มีสิทธิ์ดู")  # พนักงานเห็นเฉพาะของตัวเอง ฝ่ายบัญชีไม่เห็นฉบับร่าง
        ss.pop("open_id", None)
        c.close()
        return
    if ss.get("open_id") and st.button("← เลือกเอกสารอื่น"):
        ss.pop("open_id", None)
        st.rerun()

    st.markdown(f"### {r['code']} &nbsp; {ui.status_chip(r['status'])}", unsafe_allow_html=True)
    st.caption(f"ผู้เบิก {r['owner_name']} · {r['owner_dept']} · ไฟล์ {r['filename']} · อ่านด้วย {r.get('provider') or '-'}"
               + (f" ({r['model']})" if r.get("model") else ""))
    if r.get("is_mock"):
        st.markdown('<div class="mock">MOCK — ข้อมูลนี้ไม่ได้มาจาก AI จริง</div>', unsafe_allow_html=True)
    if r.get("extraction_error"):
        st.error(f"AI อ่านเอกสารไม่สำเร็จ: {r['extraction_error']} — กรอกข้อมูลจากต้นฉบับเองได้ ระบบจะตรวจกฎให้ใหม่")
    warns = [i for i in (r.get("quality") or {}).get("issues", []) if i["severity"] == "warn"]
    if warns:
        st.info("คุณภาพภาพ: " + " · ".join(f"{i['message']}" for i in warns))
    if r["status"] == "NEED_CORRECTION" and r.get("decision_note"):
        st.warning(f"ฝ่ายบัญชีส่งกลับให้แก้ไข: {r['decision_note']}")
    if r["status"] in ("APPROVED", "REJECTED"):
        st.info(f"{db.STATUS_TH[r['status']]} โดย {r['reviewer']} เมื่อ {r['decided_at']}" + (f" · เหตุผล: {r['decision_note']}" if r.get("decision_note") else ""))

    can_edit = (user["role"] == "employee" and r["status"] in db.EDITABLE_BY_EMPLOYEE) or \
               (user["role"] != "employee" and r["status"] in ("SUBMITTED", "REVIEWING"))
    left, right = st.columns([1, 1.25], gap="large")
    with left:
        _image(r)
    with right:
        t1, t2, t3 = st.tabs(["ข้อมูลที่อ่านได้", "ผลตรวจรายกฎ", "ประวัติและความคิดเห็น"])
        with t1:
            if not can_edit:
                st.caption("เอกสารนี้ล็อกแล้ว แก้ไขไม่ได้")
            v, ai, conf, edited, states = r["values"], r["ai_values"], r["conf"], r["edited"], r["states"]
            doc_type = v.get("document_type") or "unknown"
            from edi.rules import DOC_LABELS
            st.markdown(f"ประเภทเอกสารที่ AI ระบุ: **{DOC_LABELS.get(doc_type, doc_type)}**")
            with st.form(f"f-{rid}"):
                vals = {}
                cols = st.columns(2)
                for i, k in enumerate(service.EDIT_FIELDS):
                    cur = v.get(k)
                    label = service.FIELD_LABELS[k]
                    note = ""
                    if k in edited:
                        e = edited[k]
                        note = f"แก้โดย {e['by']} (AI อ่านว่า: {e.get('ai_value') if e.get('ai_value') is not None else 'ไม่พบ'})"
                    elif states.get(k) == "unreadable":
                        note = "AI อ่านไม่ชัด — ตรวจกับต้นฉบับ"
                    elif cur not in (None, "") and conf.get(k, 1) < 0.8:
                        note = f"AI มั่นใจต่ำ ({conf.get(k, 0):.0%})"
                    vals[k] = cols[i % 2].text_input(label, value="" if cur is None else (f"{cur:.2f}" if isinstance(cur, float) else str(cur)),
                                                     key=f"{rid}-{k}", disabled=not can_edit, help=note or None)
                    if note:
                        cols[i % 2].markdown(f'<div class="edited">{html.escape(note)}</div>', unsafe_allow_html=True)
                st.markdown("**ข้อมูลการเบิก**")
                cats = list(service.CATEGORIES)
                cat = st.selectbox("หมวดค่าใช้จ่าย *", [""] + cats, index=(cats.index(r["category"]) + 1) if r.get("category") in cats else 0,
                                   format_func=lambda x: service.CATEGORIES.get(x, "— เลือกหมวด —"), disabled=not can_edit, key=f"{rid}-cat")
                if r.get("ai_category"):
                    st.caption(f"AI เสนอ: {service.category_label(r['ai_category'])} ({(r.get('ai_category_conf') or 0):.0%}) — ผู้เบิกต้องยืนยันเอง")
                a, b = st.columns(2)
                client = a.text_input("ชื่อลูกค้า (บังคับสำหรับค่ารับรอง)", value=r.get("client_name") or "", disabled=not can_edit, key=f"{rid}-cn")
                company = b.text_input("บริษัทลูกค้า (บังคับสำหรับค่ารับรอง)", value=r.get("client_company") or "", disabled=not can_edit, key=f"{rid}-cc")
                purpose = st.text_input("วัตถุประสงค์ / รายละเอียด", value=r.get("purpose") or "", disabled=not can_edit, key=f"{rid}-pp")
                saved = st.form_submit_button("บันทึกและตรวจกฎซ้ำ", disabled=not can_edit, width="stretch")
            if saved:
                try:
                    service.save_edits(c, user, rid, vals, {"category": cat, "client_name": client, "client_company": company, "purpose": purpose})
                    st.toast("บันทึกแล้ว ระบบตรวจกฎใหม่ให้แล้ว")
                    st.rerun()
                except service.Denied as e:
                    st.error(str(e))
            items = v.get("items") or []
            if items:
                with st.expander(f"รายการสินค้า ({len(items)})"):
                    st.dataframe(items, hide_index=True, width="stretch")
        with t2:
            _rules(r)
        with t3:
            _timeline(c, r)
            st.divider()
            for cm in db.comments(c, rid):
                st.markdown(f"**{html.escape(cm['actor'])}** <span style='color:#5B6678;font-size:.8rem'>{cm['ts']}</span><br>{html.escape(cm['text'])}",
                            unsafe_allow_html=True)
            with st.form(f"cm-{rid}", clear_on_submit=True):
                txt = st.text_area("เพิ่มความคิดเห็น")
                if st.form_submit_button("ส่งความคิดเห็น") and txt.strip():
                    db.add_comment(c, user, rid, txt)
                    st.rerun()

        st.divider()
        if user["role"] == "employee":
            _employee_actions(c, user, r)
        else:
            _accounting_actions(c, user, r)
    c.close()


def _employee_actions(c, user, r):
    if r["status"] not in db.EDITABLE_BY_EMPLOYEE:
        st.caption("ส่งแล้ว ระบบล็อกรายการไว้ ติดตามสถานะได้ที่หน้า เอกสารของฉัน · ส่งกระดาษต้นฉบับให้ฝ่ายบัญชีตามปกติ")
        return
    probs = service.submit_problems(r)
    for p in probs:
        st.write("• " + p)
    if r["ai_status"] != "PASS" and not probs:
        st.info(f"ผลระบบเป็น {r['ai_status']} — ส่งได้ ฝ่ายบัญชีจะตรวจตามเหตุผลรายกฎ (ถ้าเห็นว่า AI อ่านผิด ให้แก้ค่าแล้วกดบันทึกก่อน)")
    a, b = st.columns([2, 1])
    if a.button("ส่งเบิก", type="primary", width="stretch", disabled=bool(probs), icon=":material/send:"):
        try:
            service.submit(c, user, r["id"])
            st.success("ส่งแล้ว รายการถูกล็อก")
            st.rerun()
        except service.Denied as e:
            st.error(str(e))
    if r["status"] == "DRAFT" and b.button("ลบฉบับร่าง", width="stretch"):
        service.delete_draft(c, user, r["id"])
        ss.pop("open_id", None)
        st.rerun()


def _accounting_actions(c, user, r):
    if r["status"] == "SUBMITTED":
        if st.button("รับเอกสารเข้าตรวจ", type="primary", icon=":material/assignment_ind:"):
            service.start_review(c, user, r["id"])
            st.rerun()
    if r["status"] not in ("SUBMITTED", "REVIEWING"):
        return
    st.markdown("**ตัดสินเอกสาร** (AI อนุมัติเองไม่ได้)")
    if r["ai_status"] != "PASS":
        st.caption(f"ผลระบบเป็น {r['ai_status']} — ถ้าจะอนุมัติ ต้องระบุเหตุผล (บันทึกเป็นการอนุมัติสวนผลระบบ)")
    note = st.text_area("เหตุผล / หมายเหตุ (บังคับเมื่อส่งกลับ ไม่อนุมัติ หรืออนุมัติสวนผลระบบ)", key=f"note-{r['id']}")
    b = st.columns(3)
    for col, dec, lab, typ in ((b[0], "APPROVED", "อนุมัติ", "primary"), (b[1], "NEED_CORRECTION", "ส่งกลับแก้ไข", "secondary"),
                               (b[2], "REJECTED", "ไม่อนุมัติ", "secondary")):
        if col.button(lab, type=typ, key=f"{dec}-{r['id']}", width="stretch"):
            try:
                service.decide(c, user, r["id"], dec, note)
                st.success("บันทึกการตัดสินแล้ว")
                st.rerun()
            except service.Denied as e:
                st.error(str(e))
