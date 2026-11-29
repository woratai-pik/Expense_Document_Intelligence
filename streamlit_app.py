"""Expense Document Intelligence — ระบบตรวจสอบใบกำกับภาษีสำหรับเบิกค่าใช้จ่ายพนักงาน
หลักการ: AI อ่าน · กฎตรวจ · คนตัดสิน

รัน:  streamlit run streamlit_app.py
ตั้งค่าด้วยตัวแปรแวดล้อม (ดู .env.example): EXTRACTOR, OLLAMA_MODEL, OLLAMA_URL, DB_PATH, FILES_DIR, DEMO_MODE"""
import time

import streamlit as st

import ui
from edi import db, service

st.set_page_config(page_title="Expense Document Intelligence", page_icon=":material/receipt_long:", layout="wide")
ss = st.session_state


@st.cache_resource
def _init():
    c = db.connect()
    db.seed(c)
    c.close()
    return True


_init()


def login_page():
    ui.setup("เข้าสู่ระบบด้วยบัญชีผู้ใช้ของคุณ")
    _, mid, _ = st.columns([1, 1.2, 1])
    with mid.container(border=True):
        st.subheader("เข้าสู่ระบบ")
        with st.form("login"):
            u = st.text_input("ชื่อผู้ใช้")
            p = st.text_input("รหัสผ่าน", type="password")
            ok = st.form_submit_button("เข้าสู่ระบบ", type="primary", width="stretch")
        if ok:
            if ss.get("fails", 0) >= 5:
                st.error("ลองผิดหลายครั้งเกินไป กรุณารอสักครู่แล้วรีเฟรชหน้า")
            else:
                c = db.connect()
                user = db.login(c, u, p)
                if user:
                    db.audit(c, user, "login")
                    c.commit()
                c.close()
                if user:
                    ss["user"] = user
                    ss["fails"] = 0
                    st.rerun()
                ss["fails"] = ss.get("fails", 0) + 1
                time.sleep(1)
                st.error("ชื่อผู้ใช้หรือรหัสผ่านไม่ถูกต้อง")
        from edi import config
        if config.DEMO_MODE:
            st.markdown('<div class="tip"><b>โหมดทดลอง:</b> พนักงานขาย <code>somchai</code>, <code>manee</code> · ฝ่ายบัญชี <code>wipa</code> · '
                        'ผู้ดูแล <code>admin</code> · รหัสผ่าน <code>demo1234</code><br>ใช้กับใบกำกับตัวอย่างเท่านั้น ห้ามใช้ข้อมูลจริง</div>',
                        unsafe_allow_html=True)


user = ss.get("user")
if not user:
    login_page()
    st.stop()

from views import accounting, admin, employee, receipt_page  # noqa: E402

if user["role"] == "employee":
    pages = [st.Page(employee.home, title="เอกสารของฉัน", icon=":material/list_alt:", url_path="my", default=True),
             st.Page(employee.upload, title="ยื่นเบิกใหม่", icon=":material/upload_file:", url_path="upload"),
             st.Page(receipt_page.render, title="ตรวจ แก้ และส่ง", icon=":material/fact_check:", url_path="doc")]
else:
    pages = [st.Page(accounting.dashboard, title="Dashboard", icon=":material/monitoring:", url_path="dashboard", default=True),
             st.Page(accounting.documents, title="ตารางเอกสาร", icon=":material/table_view:", url_path="documents"),
             st.Page(receipt_page.render, title="ตรวจเอกสาร", icon=":material/fact_check:", url_path="doc"),
             st.Page(accounting.export, title="Export", icon=":material/download:", url_path="export"),
             st.Page(accounting.settings, title="ตั้งค่าบริษัท", icon=":material/apartment:", url_path="settings"),
             st.Page(accounting.logs, title="Audit log และ AI log", icon=":material/history:", url_path="logs")]
    if user["role"] == "admin":
        pages.append(st.Page(admin.users, title="ผู้ใช้และสิทธิ์", icon=":material/group:", url_path="users"))
ss["pages"] = {p.url_path: p for p in pages}

with st.sidebar:
    st.markdown(f"**{user['display_name']}**  \n{db.ROLES[user['role']]}" + (f" · {user['dept']}" if user["dept"] else ""))
    st.caption(f"ตัวอ่านเอกสาร: {service.reader_label()}")
    if st.button("ออกจากระบบ", width="stretch"):
        ss.clear()
        st.rerun()
st.navigation(pages).run()
