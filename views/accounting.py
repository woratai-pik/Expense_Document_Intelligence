"""ฝ่ายบัญชี: Dashboard, ตารางเอกสาร, Export, ตั้งค่าบริษัท, Audit log และ AI log"""
import datetime as dt
import statistics

import pandas as pd
import streamlit as st

import ui
from edi import db, service
from edi.thai import PROVINCES

ss = st.session_state
VISIBLE = ["SUBMITTED", "REVIEWING", "NEED_CORRECTION", "APPROVED", "REJECTED"]  # ฝ่ายบัญชีไม่เห็นฉบับร่าง


def _rows(c):
    return db.list_receipts(c, statuses=VISIBLE)


def _pct(vals, p):
    v = sorted(vals)
    return v[min(len(v) - 1, int(round(p * (len(v) - 1))))] if v else None


def dashboard():
    ui.setup("Dashboard ฝ่ายบัญชี")
    c = db.connect()
    rows = _rows(c)
    calls = [dict(x) for x in c.execute("SELECT * FROM ai_calls ORDER BY id").fetchall()]
    c.close()
    pend = [r for r in rows if r["status"] in ("SUBMITTED", "REVIEWING")]
    k = st.columns(5)
    k[0].metric("รอตรวจ", len(pend))
    k[1].metric("ผลระบบ REVIEW / FAIL ที่รอ", sum(1 for r in pend if r["ai_status"] != "PASS"))
    k[2].metric("ส่งกลับให้แก้", sum(1 for r in rows if r["status"] == "NEED_CORRECTION"))
    k[3].metric("อนุมัติแล้ว", sum(1 for r in rows if r["status"] == "APPROVED"))
    k[4].metric("ยอดรอตรวจรวม (บาท)", f"{sum(float(r['values'].get('total_amount') or 0) for r in pend):,.2f}")
    if pend and st.button(f"ตรวจเอกสารที่รอ ({len(pend)})", type="primary"):
        ss["open_id"] = pend[-1]["id"]
        st.switch_page(ss["pages"]["doc"])
    if not rows:
        st.info("ยังไม่มีเอกสารที่ส่งเข้ามา")
        return
    df = pd.DataFrame([{"วันที่": (r.get("submitted_at") or r["created_at"])[:10], "สถานะ": db.STATUS_TH[r["status"]],
                        "หมวด": service.category_label(r.get("category")), "ผลระบบ": r["ai_status"],
                        "ยอด": float(r["values"].get("total_amount") or 0)} for r in rows])
    period = st.segmented_control("ช่วงเวลา", ["รายวัน", "รายเดือน"], default="รายวัน")
    df["ช่วง"] = df["วันที่"] if period != "รายเดือน" else df["วันที่"].str[:7]
    a, b = st.columns(2)
    with a.container(border=True):
        st.markdown("**จำนวนเอกสารตามช่วงเวลา**")
        st.bar_chart(df.groupby(["ช่วง", "สถานะ"]).size().unstack(fill_value=0))
    with b.container(border=True):
        st.markdown("**ยอดเงินตามหมวด (บาท)**")
        st.bar_chart(df.groupby("หมวด")["ยอด"].sum(), color="#0B7A75", horizontal=True)
    a, b = st.columns(2)
    with a.container(border=True):
        st.markdown("**ผลตรวจของระบบ**")
        st.bar_chart(df["ผลระบบ"].value_counts(), color="#0B7A75")
    with b.container(border=True):
        st.markdown("**AI: ต้นทุนและเวลา** (ทุกการเรียกถูกบันทึก)")
        lat = [x["total_ms"] / 1000 for x in calls if x["ok"] and x["total_ms"]]
        x = st.columns(3)
        x[0].metric("เรียก AI แล้ว", f"{sum(1 for y in calls if y['provider'])} ครั้ง")
        x[1].metric("เวลา P50 / P95", f"{_pct(lat, .5):.0f} / {_pct(lat, .95):.0f} วิ" if lat else "—")
        x[2].metric("ต้นทุนรวม", f"{sum(y['cost_usd'] or 0 for y in calls):.2f} บาท")
        st.caption(f"ภาพที่ถูก quality gate ปฏิเสธก่อนเรียก AI: {sum(1 for y in calls if not y['provider'])} ภาพ · ตัวอ่านตอนนี้: {service.reader_label()}")
    _kpi(rows)


def _kpi(rows):
    with st.expander("KPI จากการใช้งานจริง (เทียบผลระบบกับการตัดสินของฝ่ายบัญชี)"):
        ap = [r for r in rows if r["status"] == "APPROVED"]
        rj = [r for r in rows if r["status"] == "REJECTED"]
        fa = sum(1 for r in rj if r["ai_status"] == "PASS")
        fr = sum(1 for r in ap if r["ai_status"] != "PASS")
        ed = [len(r["edited"]) for r in rows]
        k = st.columns(4)
        k[0].metric("False acceptance (เป้า ≤ 2%)", f"{100 * fa / len(rj):.1f}%" if rj else "—", help=f"ใบที่ไม่อนุมัติแต่ระบบให้ PASS · n={len(rj)}")
        k[1].metric("False rejection (เป้า ≤ 15%)", f"{100 * fr / len(ap):.1f}%" if ap else "—", help=f"ใบที่อนุมัติแต่ระบบไม่ให้ PASS · n={len(ap)}")
        k[2].metric("ช่องที่คนแก้ต่อใบ (เป้า ≤ 1)", f"{statistics.mean(ed):.2f}" if ed else "—", help=f"n={len(ed)}")
        k[3].metric("อนุมัติสวนผลระบบ", sum(1 for r in ap if r.get("override_reason")))
        st.caption("ตัวเลขผลวัดอย่างเป็นทางการมาจาก eval/run_eval.py บนชุดทดสอบที่มีเฉลย ส่วนนี้คือข้อมูลจากการใช้งานจริงในระบบ · "
                   "เวลาที่ฝ่ายบัญชีใช้ตรวจต่อใบ (เป้า ≤ 30 วินาที) ต้องจับเวลาผู้ทดสอบ")


def _filtered(rows, key):
    f = st.columns([2, 1, 1, 1])
    q = f[0].text_input("ค้นหา (เลขที่ / ผู้เบิก / ผู้ขาย / เลขที่ใบกำกับ)", key=f"q-{key}")
    stt = f[1].multiselect("สถานะ", VISIBLE, format_func=db.STATUS_TH.get, key=f"s-{key}")
    res = f[2].multiselect("ผลระบบ", ["PASS", "REVIEW", "FAIL"], key=f"r-{key}")
    cat = f[3].multiselect("หมวด", list(service.CATEGORIES), format_func=service.category_label, key=f"c-{key}")
    g = st.columns([1, 1, 2])
    d0 = g[0].date_input("ตั้งแต่", value=None, key=f"d0-{key}")
    d1 = g[1].date_input("ถึง", value=None, key=f"d1-{key}")
    out = []
    for r in rows:
        v = r["values"]
        day = (r.get("submitted_at") or r["created_at"])[:10]
        if q and q.lower() not in " ".join(str(x or "") for x in (r["code"], r["owner_name"], v.get("seller_name"), v.get("invoice_number"))).lower():
            continue
        if stt and r["status"] not in stt or res and r["ai_status"] not in res or cat and r.get("category") not in cat:
            continue
        if d0 and day < d0.isoformat() or d1 and day > d1.isoformat():
            continue
        out.append(r)
    return out


def documents():
    ui.setup("ตารางเอกสาร")
    c = db.connect()
    rows = _filtered(_rows(c), "docs")
    c.close()
    if not rows:
        st.info("ไม่พบเอกสาร")
        return
    df = pd.DataFrame([{"id": r["id"], "เลขที่": r["code"], "ผู้เบิก": r["owner_name"], "ผู้ขาย": r["values"].get("seller_name"),
                        "หมวด": service.category_label(r.get("category")), "ยอดรวม": r["values"].get("total_amount"),
                        "ผลระบบ": r["ai_status"], "สถานะ": db.STATUS_TH[r["status"]],
                        "ยื่นเมื่อ": (r.get("submitted_at") or r["created_at"])[:16]} for r in rows])
    st.caption(f"{len(df)} รายการ · คลิกแถวเพื่อเปิดตรวจ · คลิกหัวคอลัมน์เพื่อเรียง")
    ev = st.dataframe(df.drop(columns=["id"]), hide_index=True, width="stretch", on_select="rerun", selection_mode="single-row",
                      column_config={"ยอดรวม": st.column_config.NumberColumn(format="%.2f")})
    if ev.selection.rows:
        ss["open_id"] = int(df.iloc[ev.selection.rows[0]]["id"])
        st.switch_page(ss["pages"]["doc"])


def export():
    ui.setup("Export ข้อมูลให้ฝ่ายบัญชีใช้ต่อ")
    c = db.connect()
    rows = _filtered(_rows(c), "exp")
    st.caption(f"เลือกได้ {len(rows)} รายการตามตัวกรอง")
    if rows:
        stamp = dt.datetime.now().strftime("%Y%m%d-%H%M")
        a = st.columns(4)
        a[0].download_button("Excel (3 sheet)", service.export_excel(c, rows), f"expense-{stamp}.xlsx", width="stretch",
                             mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", icon=":material/table:")
        a[1].download_button("CSV", service.export_csv(rows), f"expense-{stamp}.csv", "text/csv", width="stretch", icon=":material/csv:")
        a[2].download_button("JSON", service.export_json(rows), f"expense-{stamp}.json", "application/json", width="stretch", icon=":material/data_object:")
        a[3].download_button("ZIP ภาพ + manifest", service.export_zip(rows), f"expense-{stamp}.zip", "application/zip", width="stretch",
                             icon=":material/folder_zip:")
        st.markdown("- **Excel**: sheet รายการเบิก, ผลตรวจรายกฎ, Audit log\n- **ZIP**: ภาพต้นฉบับทุกใบ + manifest.csv (SHA-256) + data.json "
                    "สำหรับค้นย้อนหลังเมื่อ auditor สุ่มตรวจ")
        db.audit(c, ss["user"], "export_view", note=f"{len(rows)} รายการ")
        c.commit()
    c.close()


def settings():
    ui.setup("ตั้งค่าบริษัท (Company Master Data)")
    c = db.connect()
    co = db.get_company(c)
    st.caption("กฎ R2 (ชื่อผู้ซื้อ) และ R3 (เลขผู้เสียภาษีผู้ซื้อ) เทียบกับข้อมูลนี้ · C1 ใช้จังหวัดเพื่อตรวจค่าที่พักต่างจังหวัด")
    with st.form("company"):
        name = st.text_input("ชื่อบริษัท (ตามที่ต้องปรากฏบนใบกำกับ)", co.get("name") or "")
        tax = st.text_input("เลขประจำตัวผู้เสียภาษี (13 หลัก)", co.get("tax_id") or "")
        addr = st.text_area("ที่อยู่", co.get("address") or "")
        prov = st.selectbox("จังหวัดที่ตั้งบริษัท", PROVINCES, index=PROVINCES.index(co["province"]) if co.get("province") in PROVINCES else 0)
        if st.form_submit_button("บันทึก", type="primary"):
            try:
                service.save_company(c, ss["user"], {"name": name, "tax_id": tax, "address": addr, "province": prov})
                st.success("บันทึกแล้ว (เอกสารที่ส่งหลังจากนี้จะตรวจกับข้อมูลใหม่)")
            except service.Denied as e:
                st.error(str(e))
    st.caption(f"แก้ไขล่าสุด {co.get('updated_at')} โดย {co.get('updated_by')}")
    c.close()


def logs():
    ui.setup("Audit log และ AI log")
    c = db.connect()
    t1, t2 = st.tabs(["Audit log (ทุกการกระทำ แก้/ลบย้อนหลังไม่ได้)", "AI log (เวลา, token, ต้นทุน)"])
    with t1:
        df = pd.read_sql_query("SELECT a.ts AS เวลา, a.actor AS ผู้ทำ, a.role AS บทบาท, r.code AS เอกสาร, a.action AS การกระทำ, a.field AS ช่อง, "
                               "a.old_value AS ค่าเดิม, a.new_value AS ค่าใหม่, a.note AS หมายเหตุ FROM audit_logs a "
                               "LEFT JOIN receipts r ON r.id=a.receipt_id ORDER BY a.id DESC LIMIT 2000", c)
        q = st.text_input("ค้นหาใน audit log")
        if q:
            df = df[df.apply(lambda row: q.lower() in " ".join(str(x) for x in row.values).lower(), axis=1)]
        st.dataframe(df, hide_index=True, width="stretch")
    with t2:
        df = pd.read_sql_query("SELECT ts AS เวลา, filename AS ไฟล์, provider AS ตัวอ่าน, model AS โมเดล, ok AS สำเร็จ, "
                               "ROUND(latency_ms/1000.0,1) AS 'เวลา AI (วิ)', ROUND(total_ms/1000.0,1) AS 'เวลารวม (วิ)', "
                               "input_tokens AS 'token เข้า', output_tokens AS 'token ออก', cost_usd AS ต้นทุน, note AS หมายเหตุ "
                               "FROM ai_calls ORDER BY id DESC LIMIT 2000", c)
        st.dataframe(df, hide_index=True, width="stretch")
        st.caption("ทุกตัวอ่านในระบบรันบนเครื่องและไม่มีค่าบริการ ต้นทุนจึงเป็น 0")
    c.close()
