#!/usr/bin/env python3
"""센터 출석 | Python 3.10+ / reportlab. 기본 실행은 로컬 테스트용입니다."""
import argparse
from contextlib import closing
from datetime import datetime, timedelta, timezone
from hashlib import pbkdf2_hmac, sha256
from hmac import compare_digest
from html import escape
import json
import logging
import os
import re
import secrets
import sqlite3
from socketserver import ThreadingMixIn
import threading
import time
from urllib.parse import parse_qs, urlsplit
from urllib.request import Request, urlopen
from wsgiref.simple_server import WSGIServer, make_server
from wsgiref.util import setup_testing_defaults

KST = timezone(timedelta(hours=9))
PARTS = ('가슴', '등', '어깨', '팔', '하체', '코어')
LAB = {'personal': '개인 운동만', 'pt': 'PT만', 'both': '개인 운동 + PT', 'absent': '미출석'}
LOG = logging.getLogger('center-attendance')

def now():
    return datetime.now(KST)

def stamp(d):
    return d.strftime('%Y-%m-%d %H:%M:%S')

def today(d):
    return d.date().isoformat()

def esc(x):
    return escape(str(x), quote=True)

def token():
    return secrets.token_urlsafe(24)

def digest(s):
    return sha256(s.encode()).hexdigest()

def pin_hash(pin, salt):
    return pbkdf2_hmac('sha256', pin.encode(), bytes.fromhex(salt), 600_000).hex()

SCHEMA = '''
CREATE TABLE IF NOT EXISTS members(id INTEGER PRIMARY KEY, login TEXT NOT NULL UNIQUE, name TEXT NOT NULL, salt TEXT NOT NULL, secret TEXT NOT NULL, active INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS member_state(seq INTEGER PRIMARY KEY, member INTEGER NOT NULL REFERENCES members(id), active INTEGER NOT NULL, at TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS state_lookup ON member_state(member,at,seq);
CREATE TABLE IF NOT EXISTS sessions(id TEXT PRIMARY KEY, role TEXT NOT NULL, member INTEGER REFERENCES members(id), guard TEXT NOT NULL, expires INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS qr(month TEXT PRIMARY KEY, code TEXT NOT NULL UNIQUE);
CREATE TABLE IF NOT EXISTS visits(member INTEGER NOT NULL REFERENCES members(id), day TEXT NOT NULL, kind TEXT NOT NULL CHECK(kind IN ('personal','pt')), parts TEXT NOT NULL DEFAULT '', cardio INTEGER, question TEXT NOT NULL DEFAULT '', at TEXT NOT NULL, PRIMARY KEY(member,day,kind));
CREATE INDEX IF NOT EXISTS visits_day ON visits(day);
CREATE TABLE IF NOT EXISTS rewards(member INTEGER NOT NULL REFERENCES members(id), month TEXT NOT NULL, earned TEXT NOT NULL, used TEXT, PRIMARY KEY(member,month));
CREATE TABLE IF NOT EXISTS notices(id INTEGER PRIMARY KEY, k TEXT UNIQUE, at TEXT NOT NULL, title TEXT NOT NULL, body TEXT NOT NULL, send_state TEXT NOT NULL, next_try INTEGER NOT NULL DEFAULT 0, tries INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS limits(key TEXT PRIMARY KEY, start INTEGER NOT NULL, n INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS meta(key TEXT PRIMARY KEY, val TEXT NOT NULL);
'''

CSS = '''
:root{color-scheme:light;--ink:#172c28;--muted:#4b6159;--green:#115940;--mint:#e4f3e9;--paper:#f2f6f2;--line:#d6e2d9}*{box-sizing:border-box}body{margin:0;background:var(--paper);color:var(--ink);font:16px/1.6 system-ui,-apple-system,"Malgun Gothic",sans-serif;word-break:keep-all;overflow-wrap:anywhere}a{color:var(--green)}header{background:#143c31;color:#fff}header .frame{padding-top:.75rem;padding-bottom:.75rem}header .row{justify-content:space-between}header a{color:#fff;font-weight:700;text-decoration:none}.frame{max-width:890px;margin:auto;padding:1rem clamp(.85rem,4vw,2rem)}main{padding-bottom:3rem!important}h1,h2,h3,p{margin:0 0 .6rem}h1{font-size:clamp(1.65rem,5vw,2.55rem);line-height:1.22;letter-spacing:-.035em}h2{font-size:1.21rem}h3{font-size:1.04rem}.hero,.card{padding:clamp(.95rem,3.5vw,1.5rem);border-radius:1rem;margin:.75rem 0 1rem}.hero{background:#164e3b;color:white}.hero p{color:#dcefe4}.hero .tag{background:#e4f3e9;color:#174b39}.card{background:white;border:1px solid var(--line)}.tag{display:inline-block;border-radius:2rem;padding:.1rem .65rem;background:var(--mint);color:var(--green);font-size:.84rem;font-weight:700;margin-bottom:.35rem}.muted,small{color:var(--muted)}.row,.actions{display:flex;flex-wrap:wrap;align-items:center;gap:.55rem .85rem}.row p,.row form,.actions form{margin:0}.actions{margin:.75rem 0}.btn,button{appearance:none;border:1px solid transparent;border-radius:.7rem;background:var(--green);color:white;font:inherit;font-weight:720;display:inline-flex;align-items:center;justify-content:center;min-height:44px;padding:.48rem .85rem;text-decoration:none;text-align:center;cursor:pointer}.sub{color:var(--green);background:#e9f3ed;border-color:var(--line)}header button{color:white;background:transparent;border-color:#82a398}.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%, 235px),1fr));gap:.8rem}.grid .card{margin:0}.stats b{font-size:1.55rem;color:var(--green)}label.field{display:block;font-weight:720;margin:.85rem 0}input:not([type=checkbox]),textarea,select{display:block;width:100%;margin-top:.24rem;border:1px solid #aebeb4;padding:.62rem .68rem;border-radius:.6rem;background:white;color:var(--ink);font:inherit;min-height:44px}textarea{resize:vertical;min-height:90px}fieldset{border:0;margin:1rem 0;padding:0}legend{font-weight:720;margin-bottom:.3rem}.chip{display:inline-flex;align-items:center;border:1px solid #b8cabf;border-radius:2rem;padding:.35rem .7rem;min-height:44px;margin:.16rem .14rem .16rem 0;gap:.35rem}.chip input{accent-color:var(--green);width:1.05rem;height:1.05rem}.hr{border-top:1px solid var(--line);padding:.65rem 0}.hr:last-child{padding-bottom:0}.msg{background:#fff4e0;border:1px solid #e5c790;padding:.7rem .9rem;border-radius:.65rem;margin:.65rem 0}.pre{white-space:pre-wrap;overflow-wrap:anywhere}.qr{width:min(100%,290px);height:auto;display:block;margin:1rem auto}code{background:var(--mint);padding:.15rem .3rem;color:var(--ink);font-size:1.05rem}progress{width:100%;accent-color:#23805d;height:1rem}summary{cursor:pointer;font-weight:720;padding:.25rem 0}.wide{width:100%}.mobile-nav{display:none}a:focus-visible,button:focus-visible,input:focus-visible,textarea:focus-visible,select:focus-visible,summary:focus-visible{outline:3px solid #28845f;outline-offset:3px}@media screen and (max-width:680px){main.has-mobile-nav{padding-bottom:calc(5.6rem + env(safe-area-inset-bottom,0px))!important}.mobile-nav{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));position:fixed;bottom:0;left:0;right:0;z-index:5;background:#fff;border-top:1px solid var(--line);padding:.38rem max(.6rem,env(safe-area-inset-right,0px)) calc(.38rem + env(safe-area-inset-bottom,0px)) max(.6rem,env(safe-area-inset-left,0px));gap:.25rem}.mobile-nav a{display:flex;align-items:center;justify-content:center;min-height:46px;text-align:center;font-size:.94rem;font-weight:750;border-radius:.55rem;text-decoration:none}.mobile-nav a[aria-current=page]{background:var(--mint);color:var(--green)}.dashboard-stats{grid-template-columns:repeat(3,minmax(0,1fr));gap:.35rem}.dashboard-stats .card{padding:.6rem .38rem;text-align:center;font-size:.81rem;line-height:1.35}.dashboard-stats b{font-size:1.23rem;display:inline-block;margin-top:.22rem}.card[id]{scroll-margin-top:.65rem;scroll-margin-bottom:5.6rem}}@media print{header,.noprint{display:none!important}body{background:white}.frame{max-width:none;padding:0}.card{border:0}.qr{width:78mm}.poster{text-align:center}}
'''

class Problem(Exception):
    def __init__(self, text, status='400 Bad Request'):
        self.text, self.status = text, status

class App:
    def __init__(self, db, admin, base='', tg_token='', tg_chat='', worker=True):
        if len(admin) < 12:
            raise ValueError('CENTER_ADMIN_PASSWORD를 12자 이상으로 설정하세요.')
        self.admin = admin
        self.guard = digest('center-admin:' + admin)
        self.db, self.base = db, base.rstrip('/')
        if self.base:
            u = urlsplit(self.base)
            if u.scheme not in ('http', 'https') or not u.hostname or u.username or u.password or u.path or u.query or u.fragment:
                raise ValueError('CENTER_PUBLIC_URL에는 경로 없이 http(s)://호스트[:포트]만 지정하세요.')
            try:
                self.base.encode('ascii')
            except UnicodeEncodeError:
                raise ValueError('CENTER_PUBLIC_URL은 ASCII 주소를 사용하세요.') from None
        self.tg = bool(tg_token and tg_chat)
        if bool(tg_token) != bool(tg_chat) or (self.tg and not re.fullmatch(r'[0-9]+:[A-Za-z0-9_-]+', tg_token)) or (self.tg and not re.fullmatch(r'[0-9]+', tg_chat)):
            raise ValueError('Telegram을 사용할 때는 봇 토큰과 개인 채팅의 숫자 ID를 모두 입력하세요.')
        self.tg_token, self.tg_chat = tg_token, tg_chat
        with closing(self.conn()) as cn, cn:
            cn.execute('PRAGMA journal_mode=WAL')
            cn.executescript(SCHEMA)
            cn.execute('INSERT OR IGNORE INTO meta VALUES (?,?)', ('next_report', today(now())))
        if worker:
            threading.Thread(target=self.loop, daemon=True, name='center-reminders').start()

    def conn(self):
        cn = sqlite3.connect(self.db, timeout=8)
        cn.row_factory = sqlite3.Row
        cn.execute('PRAGMA foreign_keys=ON')
        return cn

    def loop(self):
        while True:
            try:
                self.reports(now())
                if self.tg:
                    self.send_one()
            except Exception as ex:
                LOG.warning('알림 작업 지연: %s', type(ex).__name__)
            time.sleep(8)

    def notice(self, cn, d, title, body, k=None):
        cn.execute('INSERT OR IGNORE INTO notices(k,at,title,body,send_state) VALUES(?,?,?,?,?)', (k, stamp(d), title, body, 'pending' if self.tg else 'inbox'))

    def count(self, cn, mid, month):
        return cn.execute('SELECT COUNT(DISTINCT day) FROM visits WHERE member=? AND day LIKE ?', (mid, month+'-%')).fetchone()[0]

    def reward(self, cn, mid, d):
        month = today(d)[:7]
        if self.count(cn, mid, month) >= 20:
            return bool(cn.execute('INSERT OR IGNORE INTO rewards(member,month,earned) VALUES(?,?,?)', (mid, month, stamp(d))).rowcount)
        return False

    def split(self, cn, day, cutoff=None):
        if cutoff is None:
            members = cn.execute('SELECT id,name FROM members WHERE active=1 ORDER BY name,id').fetchall()
            visits = cn.execute('SELECT member,kind FROM visits WHERE day=?', (day,))
        else:
            members = cn.execute('SELECT m.id,m.name FROM members m WHERE (SELECT active FROM member_state WHERE member=m.id AND at<? ORDER BY at DESC,seq DESC LIMIT 1)=1 ORDER BY m.name,m.id', (cutoff,)).fetchall()
            visits = cn.execute('SELECT member,kind FROM visits WHERE day=? AND at<?', (day,cutoff))
        kinds = {}
        for v in visits:
            kinds.setdefault(v['member'],set()).add(v['kind'])
        result = {k:[] for k in LAB}
        for m in members:
            mine = kinds.get(m['id'], set())
            cat = 'both' if len(mine)==2 else next(iter(mine),'absent')
            result[cat].append(m['name'])
        return result

    def reports(self, d):
        limit_day = today(d if d.hour >= 23 else d-timedelta(days=1))
        with closing(self.conn()) as cn, cn:
            start = cn.execute("SELECT val FROM meta WHERE key='next_report'").fetchone()[0]
            if start > limit_day:
                return
            cn.execute('BEGIN IMMEDIATE')
            start = cn.execute("SELECT val FROM meta WHERE key='next_report'").fetchone()[0]
            if start > limit_day:
                return
            start = max(start, (datetime.fromisoformat(limit_day)-timedelta(days=6)).date().isoformat())
            while start <= limit_day:
                prev = (datetime.fromisoformat(start)-timedelta(days=1)).date().isoformat()
                cutoff = start+' 23:00:00'
                lower = prev+' 23:00:00'
                groups = self.split(cn, start, cutoff)
                earned = [r[0] for r in cn.execute('SELECT m.name FROM rewards r JOIN members m ON m.id=r.member WHERE r.earned>=? AND r.earned<? ORDER BY m.name,m.id', (lower,cutoff))]
                late = [r[0] for r in cn.execute('SELECT m.name FROM visits v JOIN members m ON m.id=v.member WHERE v.day=? AND v.at>=? GROUP BY m.id,m.name ORDER BY m.name,m.id', (prev,lower))]
                present = sum(len(v) for k,v in groups.items() if k!='absent')
                lines = [f'출석 {present}명 · 미출석 {len(groups["absent"])}명']
                lines += [f'{LAB[k]} ({len(v)}): '+(', '.join(v) or '없음') for k,v in groups.items()]
                lines += ['새 20일 달성: '+(', '.join(earned) or '없음'), '전날 23시 이후 추가 출석: '+(', '.join(late) or '없음')]
                self.notice(cn, d, f'{start} 출석 요약 · 23:00 기준', '\n'.join(lines), 'report:'+start)
                start = (datetime.fromisoformat(start)+timedelta(days=1)).date().isoformat()
            cn.execute("UPDATE meta SET val=? WHERE key='next_report'", (start,))

    def send_one(self):
        n = int(time.time())
        with closing(self.conn()) as cn:
            row = cn.execute("SELECT * FROM notices WHERE send_state='pending' AND next_try<=? ORDER BY id LIMIT 1", (n,)).fetchone()
        if not row:
            return
        message = row['title']+'\n'+row['body']
        if len(message.encode('utf-16-le')) // 2 > 3600:
            message = message.encode('utf-16-le')[:6600].decode('utf-16-le','ignore')+'\n… 전체 내용은 관리 화면 알림함에서 확인하세요.'
        if self.base and self.base.startswith('https://'):
            message += '\n'+self.base+'/staff/inbox'
        ok = False
        try:
            data = json.dumps({'chat_id':self.tg_chat,'text':message,'link_preview_options':{'is_disabled':True}}).encode()
            req = Request('https://api.telegram.org/bot'+self.tg_token+'/sendMessage', data=data, headers={'Content-Type':'application/json'})
            with urlopen(req, timeout=8) as resp:
                ok = json.load(resp).get('ok') is True
        except Exception as ex:
            LOG.warning('텔레그램 전송 지연: %s', type(ex).__name__)
        with closing(self.conn()) as cn, cn:
            if ok:
                cn.execute("UPDATE notices SET send_state='sent' WHERE id=?", (row['id'],))
            else:
                cn.execute('UPDATE notices SET tries=tries+1,next_try=? WHERE id=?', (n+min(1800,30*2**min(row['tries'],6)), row['id']))

    def __call__(self, env, start):
        r = Page(self, env)
        try:
            with closing(self.conn()) as cn, cn:
                out = self.route(cn, r)
        except Problem as ex:
            r.status = ex.status
            out = r.html('안내', '<div class="card msg">'+esc(ex.text)+'</div><a class="btn sub" href="/">첫 화면</a>')
        except Exception as ex:
            LOG.error('요청 처리 실패: %s', type(ex).__name__)
            r.status = '500 Internal Server Error'
            out = r.html('잠시 후 다시 시도해 주세요', '<p>요청을 처리하지 못했어요. 문제가 계속되면 관리자에게 알려주세요.</p>')
        headers = [('Content-Type',r.ctype),('Cache-Control','no-store'),('X-Content-Type-Options','nosniff'),('Referrer-Policy','no-referrer'),('Content-Security-Policy',"default-src 'none'; style-src 'unsafe-inline'; img-src 'self'; form-action 'self'; frame-ancestors 'none'; base-uri 'none'"),('X-Frame-Options','DENY')]
        if r.secure:
            headers.append(('Strict-Transport-Security','max-age=31536000'))
        headers += r.headers
        start(r.status,headers)
        return [out.encode('utf-8')]

    def login_attempt(self, cn, r, role, login):
        ip = r.env.get('REMOTE_ADDR','')
        epoch = int(time.time())
        for k, max_n in [(role+':'+ip,60),(role+':'+ip+':'+login,10)]:
            key = digest(k)
            cn.execute('INSERT INTO limits VALUES(?,?,1) ON CONFLICT(key) DO UPDATE SET n=CASE WHEN start<=? THEN 1 ELSE n+1 END,start=CASE WHEN start<=? THEN excluded.start ELSE start END', (key,epoch,epoch-900,epoch-900))
            if cn.execute('SELECT n FROM limits WHERE key=?',(key,)).fetchone()[0] > max_n:
                cn.commit()
                raise Problem('로그인 시도가 많아요. 잠시 후 다시 시도해 주세요.', '429 Too Many Requests')
        cn.execute('DELETE FROM limits WHERE start<=?', (epoch-3600,))
        cn.commit()

    def do_login(self, cn, r, role, scan=''):
        staff = role=='staff'
        if r.session and r.session['role']==role:
            return r.redir('/staff' if staff else (scan or '/member'))
        error = ''
        if r.post:
            login = r.one('login').strip().lower()[:64] if not staff else 'staff'
            supplied = r.one('pass')[:256]
            self.login_attempt(cn,r,role,login)
            if staff:
                valid = compare_digest(supplied.encode(),self.admin.encode())
                m = None
            else:
                m = cn.execute('SELECT * FROM members WHERE login=?',(login,)).fetchone()
                usr_hash = pin_hash(supplied,m['salt'] if m else '0'*32)
                valid = compare_digest(usr_hash, m['secret'] if m else '0'*64) and bool(m and m['active'])
            if valid:
                if r.sid:
                    cn.execute('DELETE FROM sessions WHERE id=?',(digest(r.sid),))
                cn.execute('DELETE FROM sessions WHERE expires<=?',(int(time.time()),))
                age = 43200 if staff else 30*86400
                sid = token()
                cn.execute('INSERT INTO sessions VALUES(?,?,?,?,?)',(digest(sid),role,None if staff else m['id'],self.guard if staff else '',int(time.time())+age))
                r.set_cookie('session',sid,age)
                return r.redir('/staff' if staff else (scan or '/member'))
            error = '<p role="alert" class="msg">로그인 정보를 확인해 주세요.</p>'
        fields = '' if staff else '<label class="field">회원 아이디<input name="login" autocomplete="username" autocapitalize="none" required maxlength="64"></label>'
        return r.html('트레이너 로그인' if staff else '회원 로그인','<div class="card">'+error+r.form('/staff/login' if staff else (scan or '/member/login'))+fields+'<label class="field">'+('관리자 비밀번호' if staff else '회원 접속 코드')+'<input name="pass" type="password" autocomplete="current-password" required maxlength="256"></label><button class="wide">로그인</button></form></div>', '처음 이용하는 회원님은 트레이너에게 아이디와 접속 코드를 받아 주세요.' if not staff else '')

    def monthly_qr(self, cn, d):
        month = today(d)[:7]
        cn.execute('INSERT OR IGNORE INTO qr VALUES(?,?)',(month,token()))
        return cn.execute('SELECT code FROM qr WHERE month=?',(month,)).fetchone()[0]

    def route(self, cn, r):
        d = now()
        day, path = today(d), r.path
        month = day[:7]
        if r.sid:
            r.session = cn.execute('SELECT s.*,m.active,m.name FROM sessions s LEFT JOIN members m ON m.id=s.member WHERE s.id=? AND s.expires>?',(digest(r.sid),int(time.time()))).fetchone()
            if r.session and ((r.session['role']=='staff' and not compare_digest(r.session['guard'],self.guard)) or (r.session['role']=='member' and not r.session['active'])):
                r.session = None
        if path=='/logout' and r.post:
            if r.sid:
                cn.execute('DELETE FROM sessions WHERE id=?',(digest(r.sid),))
            r.set_cookie('session','',0)
            return r.redir('/')
        if path=='/' and not r.post:
            return r.html('센터 출석', '<div class="card"><h2>어떤 화면으로 이동할까요?</h2><div class="actions"><a class="btn" href="/member">회원 화면</a><a class="btn sub" href="/staff">트레이너 화면</a></div></div>', '개인 운동과 PT, 센터에 나온 하루하루를 기록해요.')
        if path=='/member/login':
            return self.do_login(cn,r,'member')
        if path=='/staff/login':
            return self.do_login(cn,r,'staff')
        if path=='/member' and not r.post:
            if not r.is_role('member'):
                return r.redir('/member/login')
            return self.member_page(cn,r,d)
        if path.startswith('/scan/'):
            code = path.removeprefix('/scan/')
            qr = cn.execute('SELECT code FROM qr WHERE month=?',(month,)).fetchone()
            if not qr or not re.fullmatch(r'[A-Za-z0-9_-]{32}',code) or not compare_digest(code,qr['code']):
                raise Problem('이 QR은 사용할 수 없어요. 센터에 붙은 이번 달 QR을 찍어 주세요.', '410 Gone')
            if not r.is_role('member'):
                return self.do_login(cn,r,'member',path)
            if r.post:
                return self.save_workout(cn,r,d)
            return self.workout_form(cn,r,d)
        if path=='/staff' or path.startswith('/staff/'):
            if not r.is_role('staff'):
                if r.post:
                    raise Problem('트레이너 계정으로 다시 로그인해 주세요.', '403 Forbidden')
                return r.redir('/staff/login')
            if path=='/staff' and not r.post:
                return self.dashboard(cn,r,d)
            if path=='/staff/inbox' and not r.post:
                return self.inbox_page(cn,r)
            if path in ('/staff/qr','/staff/qr.svg') and not r.post:
                code = self.monthly_qr(cn,d)
                link = (self.base or r.origin())+'/scan/'+code
                if path.endswith('.svg'):
                    from reportlab.graphics.barcode import qrencoder
                    q = qrencoder.QRCode(None,qrencoder.QRErrorCorrectLevel.M)
                    q.addData(link)
                    q.make()
                    s = q.moduleCount+8
                    dots = ''.join(f'M{x+4} {y+4}h1v1h-1z' for y,line in enumerate(q.modules) for x,on in enumerate(line) if on)
                    r.ctype = 'image/svg+xml; charset=utf-8'
                    return f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {s} {s}" shape-rendering="crispEdges"><path fill="white" d="M0 0h{s}v{s}H0z"/><path fill="black" d="{dots}"/></svg>'
                local = urlsplit(link).hostname in ('localhost','127.0.0.1','::1')
                warn = '<p class="msg noprint">현재 주소는 이 기기에서만 열려요. 같은 Wi-Fi에서 접속할 주소 또는 운영용 HTTPS 주소로 바꾼 뒤 인쇄하세요.</p>' if local else ''
                return r.html('이번 달 인쇄용 QR',f'<section class="card poster"><span class="tag">{month} · 개인 운동 출석</span><h2>운동 끝나고, 오늘 출석을 남겨요</h2><img class="qr" src="/staff/qr.svg" width="290" height="290" alt="{month} 개인 운동 출석 QR"><p>카메라로 QR을 찍고 출석을 제출해 주세요.</p><p>근력 부위 · 유산소 시간 · 질문은 선택 입력이에요.</p></section>{warn}<div class="card noprint"><p>브라우저 메뉴의 인쇄 기능을 사용하세요. 다음 달에는 새 QR로 교체하세요.</p><a href="{esc(link)}">회원 화면 열기</a></div>')
            if r.post:
                return self.admin_action(cn,r,d)
        raise Problem('페이지를 찾을 수 없어요.', '404 Not Found')

    def workout_form(self, cn, r, d):
        mid = r.session['member']
        day = today(d)
        v = cn.execute("SELECT * FROM visits WHERE member=? AND day=? AND kind='personal'",(mid,day)).fetchone()
        selected = v['parts'].split(',') if v and v['parts'] else []
        chips = ''.join(f'<label class="chip"><input type="checkbox" name="part" value="{p}"'+(' checked' if p in selected else '')+f'>{p}</label>' for p in PARTS)
        cardio = '' if not v or v['cardio'] is None else str(v['cardio'])
        question = esc(v['question']) if v else ''
        label = '운동 기록 수정 보내기' if v else '출석하고 기록 보내기'
        extra = '<p class="tag">오늘 개인 운동 출석 완료 · 기록 수정 가능</p>' if v else ''
        return r.html('개인 운동 출석',f'<section class="card">{extra}{r.form(r.path)}<fieldset><legend>근력운동 부위 <small>· 여러 개 선택 가능</small></legend>{chips}</fieldset><label class="field">유산소 시간(분) <small>· 안 했다면 0</small><input type="number" inputmode="numeric" name="cardio" min="0" max="1440" step="1" value="{cardio}" placeholder="예: 25"></label><label class="field">트레이너에게 질문<textarea name="question" maxlength="500" placeholder="다음 PT 때 확인하고 싶은 점을 적어 주세요.">{question}</textarea></label><p class="muted">세 칸 모두 선택이에요. 비워도 출석할 수 있어요.</p><button class="wide">{label}</button></form></section>',f'{r.session["name"]} 회원님 · {day} (한국 시간)')

    def save_workout(self, cn, r, d):
        mid, day = r.session['member'], today(d)
        month = day[:7]
        parts = ','.join(p for p in PARTS if p in r.fields.get('part',[]))
        c = r.one('cardio').strip()
        if c and (not re.fullmatch(r'[0-9]{1,4}',c) or int(c)>1440):
            raise Problem('유산소 시간은 0~1440분 사이의 정수로 입력해 주세요.')
        cardio = int(c) if c else None
        question = r.one('question').strip().replace('\r\n','\n').replace('\r','\n')
        if len(question)>500:
            raise Problem('질문은 500자 이내로 적어 주세요.')
        cn.execute('BEGIN IMMEDIATE')
        m = cn.execute('SELECT active,name FROM members WHERE id=?',(mid,)).fetchone()
        if not m or not m['active']:
            raise Problem('활성 회원만 출석할 수 있어요.', '403 Forbidden')
        old = cn.execute("SELECT parts,cardio,question FROM visits WHERE member=? AND day=? AND kind='personal'",(mid,day)).fetchone()
        if old is None or tuple(old)!=(parts,cardio,question):
            cn.execute("INSERT INTO visits(member,day,kind,parts,cardio,question,at) VALUES(?,?,'personal',?,?,?,?) ON CONFLICT(member,day,kind) DO UPDATE SET parts=excluded.parts,cardio=excluded.cardio,question=excluded.question",(mid,day,parts,cardio,question,stamp(d)))
            earned = self.reward(cn,mid,d)
            days = self.count(cn,mid,month)
            cardio_label = '미입력' if cardio is None else ('안 함' if cardio==0 else f'{cardio}분')
            title = f'{m["name"]} · '+('운동 기록 수정' if old else '개인 운동 출석')+' · '+d.strftime('%H:%M')
            data = f'근력: {parts.replace(",",", ") or "미입력"}\n유산소: {cardio_label}\n질문: {question or "없음"}\n이번 달 출석 {days}일'+(' · 서비스 1회 적립' if earned else '')
            self.notice(cn,d,title,data)
        return r.redir('/member?done=1')

    def member_page(self, cn, r, d):
        mid = r.session['member']
        day = today(d)
        month = day[:7]
        days = self.count(cn,mid,month)
        kinds = {v[0] for v in cn.execute('SELECT kind FROM visits WHERE member=? AND day=?',(mid,day))}
        label = LAB['both' if len(kinds)==2 else next(iter(kinds),'absent')]
        if not kinds:
            label = '아직 출석 기록이 없어요'
        elif kinds=={'personal'}:
            label = '개인 운동'
        elif kinds=={'pt'}:
            label = 'PT'
        earned = '이번 달 목표 달성!' if days>=20 else f'서비스까지 {20-days}일 남았어요.'
        credit = cn.execute('SELECT COUNT(*) FROM rewards WHERE member=? AND used IS NULL',(mid,)).fetchone()[0]
        done = '<p class="tag">오늘 개인 운동 출석 완료 · 기록 전송 완료</p>' if r.query.get('done')==['1'] and 'personal' in kinds else ''
        return r.html('나의 센터 출석',f'<div class="card">{done}<h2>이번 달 출석 · {days}/20일</h2><progress value="{min(days,20)}" max="20" aria-label="이번 달 출석 진행"></progress><p>{earned}</p><p>미사용 서비스 <strong>{credit}회</strong></p></div><div class="card"><h2>오늘 기록</h2><p>{label}</p><p class="muted">개인 운동을 마친 뒤 센터 QR을 찍으면 출석과 운동 기록을 보낼 수 있어요.</p></div>',f'{r.session["name"]} 회원님 · {month}')

    def admin_action(self, cn, r, d):
        path, day = r.path, today(d)
        if path=='/staff/add':
            name = ' '.join(r.one('name').split())
            if not 1<=len(name)<=40 or any(not c.isprintable() for c in name):
                raise Problem('회원 이름은 1~40자의 글자로 입력해 주세요.')
            pin, salt = secrets.token_urlsafe(9),secrets.token_hex(16)
            hashed = pin_hash(pin,salt)
            cn.execute('BEGIN IMMEDIATE')
            req = r.one('once')
            if not re.fullmatch(r'[A-Za-z0-9_-]{32}', req):
                raise Problem('폼이 만료됐어요. 관리 화면에서 다시 시도해 주세요.')
            if not cn.execute('INSERT OR IGNORE INTO meta VALUES(?,?)', ('add:'+req,day)).rowcount:
                return r.redir('/staff#members')
            login = 'm'+secrets.token_hex(4)
            while cn.execute('SELECT 1 FROM members WHERE login=?',(login,)).fetchone():
                login = 'm'+secrets.token_hex(4)
            mid = cn.execute('INSERT INTO members(login,name,salt,secret,active) VALUES(?,?,?,?,1)',(login,name,salt,hashed)).lastrowid
            cn.execute('INSERT INTO member_state(member,active,at) VALUES(?,1,?)',(mid,stamp(d)))
            return self.credentials(r,name,login,pin)
        if path not in ('/staff/pt','/staff/toggle','/staff/reset','/staff/use'):
            raise Problem('페이지를 찾을 수 없어요.', '404 Not Found')
        mid = r.one('member')
        if not re.fullmatch(r'[0-9]{1,12}',mid):
            raise Problem('회원을 선택해 주세요.')
        cn.execute('BEGIN IMMEDIATE')
        m = cn.execute('SELECT * FROM members WHERE id=?',(mid,)).fetchone()
        if not m:
            raise Problem('회원을 찾을 수 없어요.')
        if path=='/staff/pt':
            if not m['active']:
                raise Problem('현재 활동 중인 회원만 PT 완료를 기록할 수 있어요.')
            cn.execute("INSERT OR IGNORE INTO visits(member,day,kind,at) VALUES(?,?,'pt',?)",(mid,day,stamp(d)))
            self.reward(cn,mid,d)
            return r.redir('/staff?pt=1#attendance')
        if path=='/staff/toggle':
            target = r.one('target')
            if target not in ('0','1'):
                raise Problem('회원 상태를 확인해 주세요.')
            v = int(target)
            if m['active']!=v:
                cn.execute('UPDATE members SET active=? WHERE id=?',(v,mid))
                cn.execute('INSERT INTO member_state(member,active,at) VALUES(?,?,?)',(mid,v,stamp(d)))
                if not v:
                    cn.execute('DELETE FROM sessions WHERE member=?',(mid,))
            return r.redir('/staff#members')
        if path=='/staff/reset':
            pin,salt = secrets.token_urlsafe(9),secrets.token_hex(16)
            cn.execute('UPDATE members SET salt=?,secret=? WHERE id=?',(salt,pin_hash(pin,salt),mid))
            cn.execute('DELETE FROM sessions WHERE member=?',(mid,))
            return self.credentials(r,m['name'],m['login'],pin)
        month = r.one('month')
        if not re.fullmatch(r'[0-9]{4}-[0-9]{2}',month):
            raise Problem('적립 월을 확인해 주세요.')
        cn.execute('UPDATE rewards SET used=? WHERE member=? AND month=? AND used IS NULL',(stamp(d),mid,month))
        return r.redir('/staff#rewards')

    def credentials(self,r,name,login,pin):
        return r.html('회원 접속 정보',f'<div class="card"><h2>{esc(name)} 회원</h2><p>아이디 <code>{esc(login)}</code></p><p>접속 코드 <code>{esc(pin)}</code></p><p class="muted">접속 코드는 이 화면에서만 볼 수 있어요. 다른 회원에게 공개되지 않게 개별 전달해 주세요.</p><a class="btn" href="/staff#members">관리 화면으로</a></div>')

    def notice_rows(self,cn,view='all'):
        dest = {'pending':'텔레그램 전송 대기','sent':'텔레그램 전송 완료','inbox':'관리 화면에서 확인'}
        queries = {
            'all': "SELECT * FROM (SELECT * FROM notices WHERE k LIKE 'report:%' ORDER BY id DESC LIMIT 14) UNION ALL SELECT * FROM (SELECT * FROM notices WHERE k IS NULL ORDER BY id DESC LIMIT 40) ORDER BY id DESC",
            'exercise': 'SELECT * FROM notices WHERE k IS NULL ORDER BY id DESC LIMIT 40',
            'report': "SELECT * FROM notices WHERE k LIKE 'report:%' ORDER BY id DESC LIMIT 14",
        }
        rows = []
        for n in cn.execute(queries[view]):
            rows.append(f'<article class="hr"><h3>{esc(n["title"])}</h3><small>{esc(n["at"])} · {dest[n["send_state"]]}</small><p class="pre">{esc(n["body"])}</p></article>')
        return ''.join(rows) or '<p>아직 들어온 알림이 없어요.</p>'

    def inbox_page(self,cn,r):
        views = {'all':'전체','exercise':'운동·질문','report':'밤 11시 요약'}
        view = r.query.get('view',['all'])[0]
        if view not in views:
            view = 'all'
        controls = ''.join(f'<a class="btn'+('' if key==view else ' sub')+f'" href="/staff/inbox?view={key}"'+(' aria-current="page"' if key==view else '')+f'>{label}</a>' for key,label in views.items())
        status = '텔레그램 전송 사용 중' if self.tg else '알림은 이 알림함에서 확인할 수 있어요. 화면을 닫아도 푸시를 받으려면 텔레그램 연결이 필요해요.'
        return r.html('트레이너 알림함',f'<nav class="actions" aria-label="알림 종류">{controls}</nav><section class="card"><div class="row"><h2>{views[view]}</h2><a class="btn sub" href="/staff/inbox?view={view}&amp;refresh={int(time.time())}">새로고침</a></div><p class="muted">{status}</p>{self.notice_rows(cn,view)}</section>','출석·운동·질문을 한 건으로 확인해요.')

    def dashboard(self, cn, r, d):
        day = today(d)
        month = day[:7]
        groups = self.split(cn,day)
        present = sum(len(v) for k,v in groups.items() if k!='absent')
        active = [m for m in cn.execute('SELECT * FROM members ORDER BY active DESC,name,id')]
        opts = ''.join(f'<option value="{m["id"]}">{esc(m["name"])} · {esc(m["login"])}</option>' for m in active if m['active'])
        earned = cn.execute('SELECT COUNT(*) FROM rewards WHERE month=?',(month,)).fetchone()[0]
        cutoff = today(d-timedelta(days=6))
        quiet = [m[0] for m in cn.execute("SELECT name FROM members m WHERE m.active=1 AND NOT EXISTS(SELECT 1 FROM visits v WHERE v.member=m.id AND v.day BETWEEN ? AND ?) ORDER BY name,id",(cutoff,day))]
        attendance = ''.join(f'<p><strong>{label} · {len(groups[k])}명</strong><br>{esc(", ".join(groups[k]) or "없음")}</p>' for k,label in LAB.items())
        member_rows = []
        progress = dict(cn.execute('SELECT member,COUNT(DISTINCT day) FROM visits WHERE day LIKE ? GROUP BY member',(month+'-%',)))
        for m in active:
            hidden = f'<input type="hidden" name="member" value="{m["id"]}">'
            state = '활동 중' if m['active'] else '비활성'
            actions = r.form('/staff/toggle')+hidden+f'<button class="sub" name="target" value="{1-m["active"]}">'+('비활성화' if m['active'] else '다시 활성화')+'</button></form>'
            reset = r.form('/staff/reset')+hidden+'<button class="sub">접속 코드 재발급</button></form>'
            member_rows.append(f'<details class="hr"><summary>{esc(m["name"])} · {progress.get(m["id"],0)}/20일 · {state}</summary><p class="muted">회원 아이디: {esc(m["login"])}</p><div class="actions">{actions}{reset}</div></details>')
        rewards = []
        for row in cn.execute('SELECT r.*,m.name FROM rewards r JOIN members m ON m.id=r.member ORDER BY (r.used IS NULL) DESC,r.earned DESC LIMIT 100'):
            use = '' if row['used'] else r.form('/staff/use')+f'<input type="hidden" name="member" value="{row["member"]}"><input type="hidden" name="month" value="{row["month"]}"><button class="sub">서비스 사용 처리</button></form>'
            rewards.append(f'<div class="hr row"><strong>{esc(row["name"])} · {row["month"]}</strong><span>{"사용 완료" if row["used"] else "미사용"}</span>{use}</div>')
        inbox = self.notice_rows(cn)
        pt_form = r.form('/staff/pt')+f'<label class="field">오늘 PT 완료 회원<select name="member" required><option value="">회원을 선택하세요</option>{opts}</select></label><button>PT 완료 기록</button></form>' if opts else '<p class="muted">회원을 먼저 추가하세요.</p>'
        added = '<p class="tag">오늘 PT 완료로 기록했어요.</p>' if r.query.get('pt')==['1'] else ''
        alerts = '텔레그램 전송 사용 중' if self.tg else '알림은 이 화면에만 저장돼요. 휴대폰 푸시는 텔레그램 설정이 필요해요.'
        stats = f'<div class="grid stats dashboard-stats"><div class="card">오늘 출석<br><b>{present}명</b></div><div class="card">오늘 미출석<br><b>{len(groups["absent"])}명</b></div><div class="card">이번 달 20일 달성<br><b>{earned}명</b></div></div>'
        body = f'''<nav class="actions" aria-label="관리 메뉴"><a class="btn" href="/staff/qr">이번 달 QR 인쇄</a><a class="btn sub" href="/staff/inbox">알림함</a><a class="btn sub" href="#members">회원</a><a class="btn sub" href="#rewards">서비스</a></nav>{stats}
        <div class="grid" style="margin-top:1rem"><section class="card" id="attendance"><h2>오늘 출석 명단</h2>{attendance}</section><section class="card"><h2>PT 수업</h2>{added}{pt_form}<div class="hr" style="margin-top:1rem"><h3>최근 7일 출석 0일 · {len(quiet)}명</h3><p>{esc(', '.join(quiet) or '없음')}</p></div></section></div>
        <section class="card" id="notices"><div class="row"><h2>알림함</h2><a class="btn sub" href="/staff?refresh={int(time.time())}#notices">새로고침</a></div><p class="muted">{alerts} · 최근 운동 기록 40건과 밤 11시 요약 14건까지 표시</p>{inbox}</section>
        <section class="card" id="members"><h2>회원 관리</h2>{r.form('/staff/add')}<input type="hidden" name="once" value="{token()}"><label class="field">새 회원 이름<input name="name" maxlength="40" required></label><button>회원 추가</button></form><div style="margin-top:1rem">{''.join(member_rows) or '<p>등록된 회원이 없어요.</p>'}</div></section>
        <section class="card" id="rewards"><h2>서비스 적립 · 사용</h2><p class="muted">센터에 나온 날을 월 20일 채우면 서비스 1회가 적립돼요. 같은 날 개인 운동과 PT를 해도 1일이에요.</p>{''.join(rewards) or '<p>아직 적립된 서비스가 없어요.</p>'}</section>'''
        return r.html('트레이너 출석 관리',body,day+' · 한국 시간')

class Page:
    def __init__(self, app, env):
        self.app, self.env = app, env
        self.path = env.get('PATH_INFO','/')
        self.query = parse_qs(env.get('QUERY_STRING','')) if len(env.get('QUERY_STRING',''))<=4000 else {}
        self.post = env.get('REQUEST_METHOD')=='POST'
        self.secure = app.base.startswith('https://') or env.get('wsgi.url_scheme')=='https'
        self.headers, self.fields, self.session = [], {}, None
        self.status, self.ctype = '200 OK','text/html; charset=utf-8'
        cookie = {}
        for item in env.get('HTTP_COOKIE','').split(';'):
            key, sep, val = item.strip().partition('=')
            if sep and re.fullmatch(r'[A-Za-z0-9_-]{32}',val):
                cookie[key] = val
        self.sid = cookie.get(self.cookie_name('session'))
        self.csrf = cookie.get(self.cookie_name('form'))
        if not self.csrf:
            self.csrf = token()
            self.set_cookie('form',self.csrf,30*86400)

    def load_form(self):
        ct = self.env.get('CONTENT_TYPE','').partition(';')[0]
        length = self.env.get('CONTENT_LENGTH','')
        if ct!='application/x-www-form-urlencoded' or not re.fullmatch(r'[0-9]{1,5}',length) or not 0<int(length)<=16000:
            raise Problem('폼 데이터를 읽을 수 없어요.')
        try:
            self.fields = parse_qs(self.env['wsgi.input'].read(int(length)).decode('utf-8'),keep_blank_values=True,max_num_fields=50,errors='strict')
        except (ValueError,UnicodeError):
            raise Problem('입력 내용을 읽을 수 없어요.') from None
        if not compare_digest(self.one('csrf').encode(),self.csrf.encode()):
            raise Problem('폼이 만료됐어요. 이전 화면을 새로고침하고 다시 시도해 주세요.', '403 Forbidden')

    def cookie_name(self, name):
        return ('__Host-' if self.secure else '')+'center_'+name

    def set_cookie(self, name, val, age):
        self.headers.append(('Set-Cookie',f'{self.cookie_name(name)}={val}; Path=/; HttpOnly; SameSite=Lax; Max-Age={age}'+('; Secure' if self.secure else '')))

    def origin(self):
        host = self.env.get('HTTP_HOST','')
        if not re.fullmatch(r'(?:[A-Za-z0-9.-]+|\[[0-9A-Fa-f:]+\])(?::[0-9]{1,5})?',host):
            raise Problem('접속 주소를 확인해 주세요.')
        return ('https' if self.secure else 'http')+'://'+host

    def one(self, field):
        return self.fields.get(field,[''])[0]

    def is_role(self, role):
        return bool(self.session and self.session['role']==role)

    def redir(self, path):
        self.status = '303 See Other'
        self.headers.append(('Location',path))
        return ''

    def form(self, action):
        return f'<form method="post" action="{esc(action)}"><input type="hidden" name="csrf" value="{self.csrf}">'

    def html(self, title, content, sub=''):
        logout = self.form('/logout')+'<button>로그아웃</button></form>' if self.session else ''
        subtitle = '<p>'+esc(sub)+'</p>' if sub else ''
        mobile = ''
        if self.is_role('staff') and self.path in ('/staff','/staff/inbox'):
            active = 'alerts' if self.path=='/staff/inbox' else 'today'
            links = [('today','/staff','오늘'),('alerts','/staff/inbox','알림함'),('members','/staff#members','회원'),('rewards','/staff#rewards','서비스')]
            mobile = '<nav class="mobile-nav noprint" aria-label="트레이너 빠른 메뉴">'+''.join(f'<a href="{href}"'+(' aria-current="page"' if active==key else '')+f'>{label}</a>' for key,href,label in links)+'</nav>'
        main_class = 'frame has-mobile-nav' if mobile else 'frame'
        return f'<!doctype html><html lang="ko"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover"><title>{esc(title)} | 센터 출석</title><style>{CSS}</style></head><body><header><div class="frame row"><a href="/">센터 출석</a>{logout}</div></header><main class="{main_class}"><section class="hero noprint"><span class="tag">센터 출석 · 운동 기록</span><h1>{esc(title)}</h1>{subtitle}</section>{content}</main>{mobile}</body></html>'

def make_app():
    return App(os.environ.get('CENTER_DB','center_attendance.sqlite3'), os.environ.get('CENTER_ADMIN_PASSWORD',''), os.environ.get('CENTER_PUBLIC_URL',''), os.environ.get('CENTER_TELEGRAM_TOKEN',''), os.environ.get('CENTER_TELEGRAM_CHAT_ID',''))

class Handler(App):
    pass

def validated_route(app, original, cn, page):
    method = page.env.get('REQUEST_METHOD','GET')
    if method not in ('GET','POST'):
        raise Problem('지원하지 않는 요청 방식이에요.', '405 Method Not Allowed')
    if page.post:
        origin = page.env.get('HTTP_ORIGIN')
        if origin and origin != (app.base or page.origin()):
            raise Problem('현재 화면의 접속 주소를 확인해 주세요.', '403 Forbidden')
        page.load_form()
    return original(app,cn,page)

_original_route = App.route
App.route = lambda self,cn,page: validated_route(self,_original_route,cn,page)

class LocalServer(ThreadingMixIn, WSGIServer):
    daemon_threads = True

if __name__=='__main__':
    parser = argparse.ArgumentParser(description='센터 출석 · 로컬/Wi-Fi 테스트 서버')
    parser.add_argument('--host',default='127.0.0.1')
    parser.add_argument('--port',default=8000,type=int)
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO)
    try:
        import reportlab
        app = make_app()
    except ImportError:
        parser.exit(2,'먼저 python -m pip install reportlab 을 실행하세요.\n')
    except (ValueError,sqlite3.Error) as ex:
        parser.exit(2,f'{ex}\n')
    with make_server(args.host,args.port,app,server_class=LocalServer) as server:
        print(f'센터 출석 테스트 서버가 {args.host}:{args.port}에서 실행 중입니다.',flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
