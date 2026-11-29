"""ส่วนหน้าตาที่ใช้ร่วมกัน: CSS, หัวเว็บ, ป้ายสถานะ, ป้ายผลตรวจ"""
import html

import streamlit as st

APP_NAME = "ระบบตรวจสอบใบกำกับภาษีสำหรับเบิกค่าใช้จ่ายพนักงาน"
ICON = ('<svg width="28" height="28" viewBox="0 0 24 24" fill="none" stroke="#fff" stroke-width="1.7" stroke-linecap="round" '
        'stroke-linejoin="round" aria-hidden="true"><path d="M6 3h12v18l-2.5-1.5L13 21l-2.5-1.5L8 21l-2-1.5z"/><path d="M9 8h6M9 12h6M9 16h3"/></svg>')
CSS = """
<style>
.block-container{max-width:1280px;padding-top:3.6rem;padding-bottom:3rem}
.app-hero{color:#1B2433;border-bottom:1px solid #D9DEE7;padding:0 0 12px 0;display:flex;align-items:center;gap:14px;flex-wrap:wrap;margin-bottom:14px}
.app-hero .ic{width:44px;height:44px;border-radius:10px;background:#0B7A75;display:flex;align-items:center;justify-content:center;flex:none}
.app-hero h1{font-size:1.25rem;line-height:1.4;margin:0;padding:0;color:#1B2433;font-weight:600}
.app-hero p{margin:0;font-size:.85rem;color:#5B6678}
.chip{display:inline-block;padding:2px 11px;border-radius:99px;font-size:.8rem;font-weight:700;white-space:nowrap}
.chip.ok{background:#DDF1E6;color:#17663F}.chip.warn{background:#FCEFD0;color:#86560F}.chip.bad{background:#FBE0DC;color:#A6412E}
.chip.info{background:#E3EAF5;color:#34507D}.chip.muted{background:#E8ECF3;color:#5B6678}.chip.na{background:#EEF1F4;color:#6B7480}
.tip{background:#EEF4F8;border-radius:10px;padding:12px 14px;font-size:.9rem;line-height:1.6;margin-bottom:.4rem}
.mock{background:#FBE0DC;color:#A6412E;border-radius:8px;padding:8px 14px;font-weight:700;margin-bottom:10px}
.rule-row{display:flex;gap:10px;align-items:flex-start;padding:6px 0;border-bottom:1px solid #EEF1F4;font-size:.92rem}
.rule-row .code{font-weight:700;color:#0B7A75;min-width:30px}
.rule-row .msg{color:#3F4A5A}
.edited{font-size:.75rem;color:#86560F}
.steps{display:flex;gap:8px 22px;flex-wrap:wrap;margin:0 0 12px 0;padding:0;list-style:none}
.steps li{display:flex;align-items:center;gap:8px;font-size:.92rem;color:#5B6678}
.steps li b{width:26px;height:26px;border-radius:50%;background:#E8ECF3;color:#5B6678;display:flex;align-items:center;justify-content:center;font-size:.8rem}
.steps li.on{color:#1B2433;font-weight:600}.steps li.on b{background:#0B7A75;color:#fff}.steps li.done b{background:#DDF1E6;color:#17663F}
</style>
"""
RULE_KIND = {"PASS": "ok", "REVIEW": "warn", "FAIL": "bad", "NOT_APPLICABLE": "na"}
RULE_TH = {"PASS": "ผ่าน", "REVIEW": "ต้องตรวจ", "FAIL": "ไม่ผ่าน", "NOT_APPLICABLE": "ไม่เกี่ยวข้อง"}


def setup(subtitle: str = "AI อ่าน · กฎตรวจ · คนตัดสิน") -> None:
    st.markdown(CSS, unsafe_allow_html=True)
    st.markdown(f'<div class="app-hero"><span class="ic">{ICON}</span><div><h1>{APP_NAME}</h1><p>{html.escape(subtitle)}</p></div></div>',
                unsafe_allow_html=True)
    from edi import service
    if service.is_mock():
        st.markdown('<div class="mock">MOCK MODE — ไม่ได้เรียก AI จริง ข้อมูลมาจากเฉลยของชุดตัวอย่าง ใช้พัฒนาหน้าจอเท่านั้น</div>',
                    unsafe_allow_html=True)


def chip(text: str, kind: str) -> str:
    return f'<span class="chip {kind}">{html.escape(text)}</span>'


def status_chip(status: str) -> str:
    from edi import db
    return chip(db.STATUS_TH.get(status, status), db.STATUS_KIND.get(status, "muted"))


def result_chip(status: str) -> str:
    return chip(f"{status} · {RULE_TH.get(status, status)}", RULE_KIND.get(status, "muted"))


def steps(active: int, names=("อัปโหลด", "ตรวจคุณภาพภาพ", "AI อ่าน + ตรวจกฎ", "ตรวจ แก้ แล้วส่ง")) -> None:
    li = "".join(f'<li class="{"on" if i == active else "done" if i < active else ""}"><b>{"✓" if i < active else i}</b>{n}</li>'
                 for i, n in enumerate(names, 1))
    st.markdown(f'<ol class="steps">{li}</ol>', unsafe_allow_html=True)
