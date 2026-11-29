"""พนักงานขาย / BD: ดูเอกสารของตัวเอง และยื่นเบิกใหม่ (มือถือใช้ได้)"""
import html

import streamlit as st

import ui
from edi import db, service

ss = st.session_state
PREPARE = ["ใบกำกับภาษีเต็มรูป หรือใบกำกับภาษี/ใบเสร็จรับเงิน (ไม่รับใบกำกับอย่างย่อและใบเสร็จทั่วไป)",
           "ภาพคมชัด เห็นครบทั้งใบ ไม่เบลอ ไม่มีเงาหรือแสงสะท้อนบังตัวเลข",
           "ใบกำกับต้องออกในนามบริษัท พร้อมเลขผู้เสียภาษีของบริษัทครบ 13 หลัก",
           "ค่ารับรองลูกค้า: เตรียมชื่อลูกค้าและชื่อบริษัทลูกค้า"]


def open_doc(rid: int) -> None:
    ss["open_id"] = rid
    st.switch_page(ss["pages"]["doc"])


def home():
    user = ss["user"]
    ui.setup("เอกสารเบิกของฉัน")
    c = db.connect()
    rows = db.list_receipts(c, user_id=user["id"])
    c.close()
    n = lambda *s: sum(1 for r in rows if r["status"] in s)  # noqa: E731
    k = st.columns(4)
    k[0].metric("ฉบับร่าง (ยังไม่ส่ง)", n("DRAFT"))
    k[1].metric("ส่งกลับให้แก้ไข", n("NEED_CORRECTION"))
    k[2].metric("รอฝ่ายบัญชี", n("SUBMITTED", "REVIEWING"))
    k[3].metric("อนุมัติแล้ว", n("APPROVED"))
    if n("NEED_CORRECTION"):
        st.warning("มีเอกสารถูกส่งกลับให้แก้ไข เปิดดูเหตุผลจากฝ่ายบัญชี แก้ แล้วส่งใหม่")
    if st.button("ยื่นเบิกใหม่", type="primary", icon=":material/add:"):
        st.switch_page(ss["pages"]["upload"])
    if not rows:
        st.info("ยังไม่มีเอกสาร กด ยื่นเบิกใหม่ เพื่อเริ่ม")
        return
    q = st.text_input("ค้นหา (เลขที่ / ผู้ขาย)", placeholder="พิมพ์เพื่อค้นหา")
    flt = st.segmented_control("สถานะ", ["ทั้งหมด"] + list(db.STATUS_TH.values()), default="ทั้งหมด")
    for r in rows:
        if flt and flt != "ทั้งหมด" and db.STATUS_TH[r["status"]] != flt:
            continue
        v = r["values"]
        if q and q.lower() not in f"{r['code']} {v.get('seller_name') or ''} {v.get('invoice_number') or ''}".lower():
            continue
        with st.container(border=True):
            a, b = st.columns([3, 1])
            amt = v.get("total_amount")
            a.markdown(f"**{r['code']}** · {html.escape(v.get('seller_name') or r['filename'])}  \n"
                       f"{service.category_label(r.get('category'))} · {'—' if amt is None else f'{amt:,.2f} บาท'} · ยื่นเมื่อ {r['created_at'][:16]}")
            a.markdown(ui.status_chip(r["status"]) + " &nbsp; ผลระบบ " + ui.result_chip(r["ai_status"] or "REVIEW"), unsafe_allow_html=True)
            if r["status"] == "NEED_CORRECTION" and r.get("decision_note"):
                a.caption(f"เหตุผลที่ส่งกลับ: {r['decision_note']}")
            label = "ตรวจ แก้ และส่ง" if r["status"] in db.EDITABLE_BY_EMPLOYEE else "ดูรายละเอียด"
            if b.button(label, key=f"open-{r['id']}", width="stretch", type="primary" if r["status"] in db.EDITABLE_BY_EMPLOYEE else "secondary"):
                open_doc(r["id"])


@st.dialog("ภาพไม่ชัดพอ กรุณาถ่ายใหม่")
def quality_dialog(bad):
    st.markdown("ระบบยังไม่ส่งภาพเหล่านี้ให้ AI อ่าน เพราะคุณภาพภาพไม่พอ (ไม่เสียเวลา/ทรัพยากรประมวลผล)")
    for name, issues in bad:
        st.markdown(f"**{html.escape(name)}**")
        for i in issues:
            st.markdown(f"- **{i['message']}** — {i['advice']}")
    st.info("ปัญหานี้คือ 'ภาพไม่ชัด' ไม่ใช่ 'ข้อมูลบนเอกสารผิด' ถ่ายใหม่แล้วอัปโหลดอีกครั้ง")
    if st.button("ถ่าย/อัปโหลดใหม่", type="primary", width="stretch"):
        ss["up_key"] = ss.get("up_key", 0) + 1
        st.rerun()


def upload():
    user = ss["user"]
    ui.setup("ยื่นเบิกใหม่: อัปโหลดใบกำกับภาษี")
    ui.steps(1)
    ss.setdefault("up_key", 0)
    ss.setdefault("done_hashes", {})
    left, right = st.columns([1, 1.4], gap="large")
    with left.container(border=True):
        st.markdown("#### สิ่งที่ต้องเตรียม")
        for t in PREPARE:
            st.markdown(f"- {t}")
        st.markdown('<div class="tip"><b>เคล็ดลับ:</b> วางเอกสารบนพื้นเรียบ ถ่ายในที่สว่าง ให้เห็นขอบครบ 4 ด้าน</div>', unsafe_allow_html=True)
    with right.container(border=True):
        st.markdown("#### อัปโหลดใบกำกับภาษี")
        files = st.file_uploader("เลือกไฟล์ JPG, PNG หรือ PDF (เลือกได้หลายใบ)", type=["jpg", "jpeg", "png", "pdf", "webp"],
                                 accept_multiple_files=True, key=f"files-{ss['up_key']}")
        cam = None
        if st.toggle("ถ่ายด้วยกล้อง", key=f"camtoggle-{ss['up_key']}"):
            cam = st.camera_input("ถ่ายใบกำกับภาษี", key=f"cam-{ss['up_key']}")
        go = st.button("อ่านและตรวจเอกสาร", type="primary", width="stretch", disabled=not (files or cam))
    if go:
        import hashlib
        items = [(f.name, f.getvalue()) for f in (files or [])]
        if cam is not None:
            items.append((f"camera-{len(ss['done_hashes']) + 1}.jpg", cam.getvalue()))
        bad, made = [], []
        c = db.connect()
        prog = st.progress(0.0, text="เริ่ม")
        for i, (name, data) in enumerate(items, 1):
            h = hashlib.sha256(data).hexdigest()
            prog.progress((i - 1) / len(items), text=f"กำลังอ่าน {name} ({i}/{len(items)}) — AI บนเครื่องอาจใช้เวลาประมาณ 1 นาทีต่อใบ")
            if h in ss["done_hashes"]:
                made.append(ss["done_hashes"][h])
                continue
            try:
                res = service.process_upload(c, user, name, data)
            except service.Denied as e:
                bad.append((name, [{"message": str(e), "advice": "เลือกไฟล์ใหม่"}]))
                continue
            if not res["ok"]:
                bad.append((name, [x for x in res["quality"]["issues"] if x["severity"] == "block"] or res["quality"]["issues"]))
            else:
                ss["done_hashes"][h] = res["receipt_id"]
                made.append(res["receipt_id"])
        prog.progress(1.0, text="เสร็จ")
        c.close()
        ss["last_made"] = made
        if bad:
            quality_dialog(bad)
    made = ss.get("last_made") or []
    if made:
        ui.steps(4)
        st.success(f"อ่านและตรวจแล้ว {len(made)} ใบ — บันทึกเป็นฉบับร่าง ตรวจค่าที่อ่านได้ เลือกหมวด แล้วกดส่งเบิก")
        c = db.connect()
        for rid in made:
            r = db.get_receipt(c, rid)
            if not r:
                continue
            with st.container(border=True):
                a, b = st.columns([3, 1])
                v = r["values"]
                a.markdown(f"**{r['code']}** · {html.escape(v.get('seller_name') or r['filename'])} · ผลระบบ "
                           + ui.result_chip(r["ai_status"] or "REVIEW"), unsafe_allow_html=True)
                if r.get("extraction_error"):
                    a.caption(f"AI อ่านไม่สำเร็จ: {r['extraction_error']} — กรอกข้อมูลเองได้")
                if b.button("ตรวจ แก้ และส่ง", key=f"go-{rid}", type="primary", width="stretch"):
                    open_doc(rid)
        c.close()
