"""ผู้ดูแลระบบ: เพิ่ม/ปิดใช้งานผู้ใช้ และกำหนดบทบาท"""
import streamlit as st
from edi import db
import ui

ss = st.session_state


def users():
    if ss["user"]["role"] != "admin":
        st.error("ไม่มีสิทธิ์เข้าหน้านี้"); st.stop()
    ui.setup("ผู้ใช้และสิทธิ์")
    c = db.connect()
    us = c.execute("SELECT id,username,display_name,dept,role,active FROM users ORDER BY id").fetchall()
    st.dataframe([{"ชื่อผู้ใช้": u["username"], "ชื่อ": u["display_name"], "หน่วยงาน": u["dept"], "บทบาท": db.ROLES[u["role"]], "ใช้งาน": bool(u["active"])} for u in us], width="stretch", hide_index=True)
    with st.container(border=True):
        st.subheader("เพิ่มผู้ใช้")
        with st.form("adduser", clear_on_submit=True):
            a, b = st.columns(2)
            un = a.text_input("ชื่อผู้ใช้ (ตัวอักษรอังกฤษ)"); dn = b.text_input("ชื่อ-นามสกุล")
            d, r = st.columns(2)
            dept = d.text_input("หน่วยงาน"); role = r.selectbox("บทบาท", list(db.ROLES), format_func=lambda x: db.ROLES[x])
            pw = st.text_input("รหัสผ่านเริ่มต้น (อย่างน้อย 8 ตัวอักษร)", type="password")
            if st.form_submit_button("เพิ่มผู้ใช้", type="primary"):
                if not un.strip() or not dn.strip() or len(pw) < 8:
                    st.error("กรอกชื่อผู้ใช้ ชื่อ และรหัสผ่านอย่างน้อย 8 ตัวอักษร")
                else:
                    try:
                        db.add_user(c, un, dn, dept, role, pw); db.audit(c, ss["user"], "add_user", note=f"{un} ({role})"); c.commit(); st.success("เพิ่มแล้ว"); st.rerun()
                    except Exception:
                        st.error("ชื่อผู้ใช้นี้มีอยู่แล้ว")
    with st.container(border=True):
        st.subheader("ปิด/เปิดใช้งานผู้ใช้")
        t = st.selectbox("เลือกผู้ใช้", [u["username"] for u in us if u["id"] != ss["user"]["id"]])
        cur = next((u for u in us if u["username"] == t), None)
        if cur and st.button("ปิดใช้งาน" if cur["active"] else "เปิดใช้งาน"):
            c.execute("UPDATE users SET active=? WHERE id=?", (0 if cur["active"] else 1, cur["id"])); db.audit(c, ss["user"], "toggle_user", note=cur["username"]); c.commit(); st.rerun()
    c.close()
