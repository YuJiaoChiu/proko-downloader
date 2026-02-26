#!/usr/bin/env python3
"""
Proko 课程下载器 (GUI版)
========================
自动下载 Proko 课程: 视频 / 字幕(VTT→SRT) / Lesson Notes(PDF) / 评论+图片

依赖: pip install requests beautifulsoup4 reportlab
"""

import tkinter as tk
from tkinter import ttk, filedialog, messagebox, scrolledtext
import threading, os, re, json, time, sys, random, html as html_mod
from pathlib import Path
from urllib.parse import urljoin, urlparse, unquote

# ── dep check ──────────────────────────────────────────────────
_miss = []
try:
    import requests
except ImportError:
    _miss.append("requests")
try:
    from bs4 import BeautifulSoup
except ImportError:
    _miss.append("beautifulsoup4")

if _miss:
    root = tk.Tk(); root.withdraw()
    messagebox.showerror("缺少依赖", f"请先运行:\npip install {' '.join(_miss)} --break-system-packages")
    sys.exit(1)

# ── constants ──────────────────────────────────────────────────
BASE = "https://www.proko.com"
UA = ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36")
HDR = {"User-Agent": UA, "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8"}
ZH_CODES = ["zh-CN","zh","zh-TW","zh-Hans","zh-Hant","Chinese"]
EN_CODES = ["en","en-US","en-GB","English"]


# ═══════════════════════════════════════════════════════════════
#  VTT → SRT
# ═══════════════════════════════════════════════════════════════
def vtt_to_srt(vtt: str) -> str:
    lines = vtt.strip().split("\n")
    start = 0
    for i, ln in enumerate(lines):
        if "-->" in ln: start = i; break
        if ln.strip() == "" and i > 0: start = i + 1; break
    entries, counter, i = [], 0, start
    while i < len(lines):
        ln = lines[i].strip()
        if not ln or ln.startswith("NOTE") or ln.startswith("STYLE"):
            i += 1; continue
        ts_line = None
        if "-->" in ln:
            ts_line = ln
        elif i+1 < len(lines) and "-->" in lines[i+1]:
            i += 1; ts_line = lines[i].strip()
        else:
            i += 1; continue
        ts_line = ts_line.replace(".", ",")
        m = re.match(r"(\d{1,2}:\d{2}:\d{2},\d{3})\s*-->\s*(\d{1,2}:\d{2}:\d{2},\d{3})", ts_line)
        if not m:
            m2 = re.match(r"(\d{2}:\d{2},\d{3})\s*-->\s*(\d{2}:\d{2},\d{3})", ts_line)
            if m2: s, e = "00:"+m2.group(1), "00:"+m2.group(2)
            else: i += 1; continue
        else:
            s, e = m.group(1), m.group(2)
        i += 1
        txt = []
        while i < len(lines) and lines[i].strip():
            c = re.sub(r"<[^>]+>", "", lines[i].strip())
            if c: txt.append(c)
            i += 1
        if txt:
            counter += 1
            entries.append(f"{counter}\n{s} --> {e}\n" + "\n".join(txt))
        i += 1
    return "\n\n".join(entries) + "\n" if entries else ""


def safe_fn(name, mx=80):
    name = re.sub(r'[<>:"/\\|?*]', "", name)
    name = re.sub(r"\s+", "_", name)
    name = re.sub(r"[^\w\-.]", "_", name)
    name = re.sub(r"_+", "_", name).strip("_. ")
    return (name[:mx] if name else "untitled")


# ═══════════════════════════════════════════════════════════════
#  Core Downloader
# ═══════════════════════════════════════════════════════════════
class Downloader:

    def __init__(self, cookie_path, out_dir, log_fn=None, prog_fn=None):
        self.out = out_dir
        self._log = log_fn or print
        self._prog = prog_fn or (lambda *a: None)
        self.stop = False
        self.sess = requests.Session()
        self.sess.headers.update(HDR)
        # 自动重试: SSL / 连接错误 / 5xx
        from requests.adapters import HTTPAdapter
        from urllib3.util.retry import Retry
        retry = Retry(total=3, backoff_factor=2,
                      status_forcelist=[500, 502, 503, 504])
        adapter = HTTPAdapter(max_retries=retry)
        self.sess.mount("https://", adapter)
        self.sess.mount("http://", adapter)
        self._load_cookies(cookie_path)

    # ── cookies ────────────────────────────────────────────────
    def _load_cookies(self, p):
        if not os.path.exists(p):
            raise FileNotFoundError(f"Cookie文件不存在: {p}")
        with open(p, "r", encoding="utf-8") as f:
            raw = json.load(f)
        
        cookie_list = raw.get("cookies", raw) if isinstance(raw, dict) else raw
        if not isinstance(cookie_list, list):
            cookie_list = []

        for c in cookie_list:
            self.sess.cookies.set(
                c.get("name",""), c.get("value",""),
                domain=c.get("domain",".proko.com"), path=c.get("path","/"),
            )
        self.log(f"✓ 已加载 {len(cookie_list)} 条Cookie")

    def log(self, m): self._log(m)

    # ── http helpers ───────────────────────────────────────────
    def _get(self, url, **kw):
        kw.setdefault("timeout", 30)
        h = dict(HDR); h["Referer"] = BASE + "/"
        kw.setdefault("headers", h)
        last_err = None
        for attempt in range(3):
            try:
                return self.sess.get(url, **kw)
            except (requests.exceptions.ConnectionError,
                    requests.exceptions.SSLError) as e:
                last_err = e
                wait = (attempt + 1) * 3
                self.log(f"  ⚠ 连接失败({str(e)[:50]}), {wait}秒后重试 ({attempt+1}/3)...")
                time.sleep(wait)
        raise last_err

    def _dl(self, url, fp, label=""):
        if not url: return False
        if os.path.exists(fp) and os.path.getsize(fp) > 1024:
            self.log(f"  ⏭ 已存在: {os.path.basename(fp)}")
            return True
            
        os.makedirs(os.path.dirname(fp), exist_ok=True)
        
        got = 0
        total = 0
        MAX_RETRIES = 5
        
        for attempt in range(MAX_RETRIES):
            if self.stop: break
            headers = {**HDR, "Referer": BASE+"/"}
            if got > 0:
                headers["Range"] = f"bytes={got}-"
                
            try:
                # 使用 stream=True 支持流式下载，同时缩短超时以便断线快速重试
                r = self.sess.get(url, stream=True, timeout=(15, 60), headers=headers)
                r.raise_for_status()
                
                # 若无 Range 支持 或 首次请求
                if attempt == 0 or r.status_code == 200:
                    total_header = r.headers.get("Content-Length")
                    if total_header: total = int(total_header)
                    if r.status_code == 200: got = 0  # 服务端不支持断点续传
                    mode = "wb" if got == 0 else "ab"
                else:
                    # 断点续传 206
                    mode = "ab"
                    cr = r.headers.get("Content-Range", "")
                    m = re.search(r"/(\d+)", cr)
                    if m: total = int(m.group(1))

                with open(fp, mode) as f:
                    for chunk in r.iter_content(512*1024):
                        if self.stop: raise InterruptedError
                        if chunk:
                            f.write(chunk)
                            got += len(chunk)
                            if total:
                                self.log(f"\r  ⬇ {label}: {got/1048576:.1f}/{total/1048576:.1f}MB ({got*100//total}%)")
                            else:
                                self.log(f"\r  ⬇ {label}: {got/1048576:.1f}MB")
                                
                if total > 0 and got < total:
                    # 提前中断
                    raise Exception("网络连接提前断开 (Incomplete Read)")
                    
                self.log(f"  ✓ {label} ({got/1048576:.1f}MB) - 完成")
                return True
                
            except InterruptedError:
                if os.path.exists(fp): os.remove(fp)
                raise
            except Exception as e:
                err_str = str(e)
                if "403" in err_str:
                    self.log(f"  🔄 链接已过期，正在刷新重试 ({attempt+1}/{MAX_RETRIES})...")
                elif "404" in err_str:
                    self.log(f"  ⚠ 资源未找到，重试中 ({attempt+1}/{MAX_RETRIES})...")
                else:
                    self.log(f"  ⚠ 网络波动({err_str[:30]}), 重试中 ({attempt+1}/{MAX_RETRIES})...")
                time.sleep(random.uniform(2.0, 5.0))
                
        self.log(f"  ✗ 下载最终失败: {label}")
        if os.path.exists(fp): os.remove(fp)
        return False

    # ═══════════════════════════════════════════════════════════
    #  课程列表
    # ═══════════════════════════════════════════════════════════
    def fetch_lessons(self, start_url):
        self.log("🔍 正在获取课程列表...")
        r = self._get(start_url); r.raise_for_status()
        
        soup = BeautifulSoup(r.text, "html.parser")
        cname = "Proko_Course"
        
        # 尝试获取课程名称
        h1 = soup.find("h1")
        if h1: cname = h1.get_text(strip=True)
        else:
            cl = soup.find("a", href=re.compile(r"/course/"))
            if cl: cname = cl.get_text(strip=True)
        
        # 提取 API 鉴权信息
        auth_hdrs = {"Accept": "application/json"}
        for k in ["uid", "client", "access-token"]:
            val = self.sess.cookies.get(k, domain="www.proko.com") or self.sess.cookies.get(k)
            if val: auth_hdrs[k] = val
            
        if not auth_hdrs.get("uid"):
            m_uid = re.search(r'uid=([^;]+);.*?client=([^;]+);.*?access-token=([^;]+)', r.text)
            if m_uid:
                auth_hdrs["uid"] = m_uid.group(1)
                auth_hdrs["client"] = m_uid.group(2)
                auth_hdrs["access-token"] = m_uid.group(3)

        lessons = []
        
        # 1. 尝试通过 API 获取完整播放列表
        m_course = re.search(r'/api/courses/([a-zA-Z0-9\-]{36})', r.text)
        if m_course:
            course_id = m_course.group(1)
            self.log(f"  正在请求课程 API (Course ID: {course_id[:8]}...)")
            try:
                pr = self.sess.get(f"{BASE}/api/courses/{course_id}/playlist", headers={**HDR, **auth_hdrs})
                if pr.status_code == 200:
                    slugs = pr.json().get("meta", {}).get("lessons", [])
                    if slugs:
                        for s in slugs:
                            t = s.replace("-", " ").title()
                            lessons.append((t, f"{BASE}/course-lesson/{s}"))
                        self.log(f"✓ (API) 找到 {len(lessons)} 个课时 — {cname}")
                        return cname, lessons
            except Exception as e:
                self.log(f"  API 请求失败: {e}")

        # 2. 降级: 获取 HTML 中的链接 (页面上可见的)
        self.log("  ⚠️ 警告: 尝试解析当前 HTML 页面的链接 (可能不完整)...")
        seen = set()
        for a in soup.find_all("a", href=True):
            h = a["href"]
            if "/course-lesson/" in h:
                full = urljoin(BASE, h)
                if full not in seen:
                    seen.add(full)
                    t = a.get_text(strip=True)
                    t = re.sub(r"^(free\s*\+?\s*)", "", t, flags=re.I).strip()
                    t = re.sub(r"^\d{1,2}:\d{2}\s*", "", t).strip()
                    if not t: t = h.split("/")[-1].replace("-"," ").title()
                    lessons.append((t, full))
        
        self.log(f"✓ (HTML 解析) 找到 {len(lessons)} 个课时 — {cname}")
        return cname, lessons

    # ═══════════════════════════════════════════════════════════
    #  解析单个课时页面
    # ═══════════════════════════════════════════════════════════
    def _parse_page(self, url):
        r = self._get(url); r.raise_for_status()
        raw = r.text
        soup = BeautifulSoup(raw, "html.parser")
        d = {"title":"", "notes":"", "comments":[], "dl_urls":[], "vim_id":None, "vim_url":None}

        # 获取更完整的 Lesson 数据 API
        slug = url.rstrip("/").split("/")[-1]
        try:
            # 需要加上授权请求头
            auth_hdrs = {"Accept": "application/json"}
            for k in ["uid", "client", "access-token"]:
                val = self.sess.cookies.get(k, domain="www.proko.com") or self.sess.cookies.get(k)
                if val: auth_hdrs[k] = val
                
            api_r = self.sess.get(f"{BASE}/api/lessons/{slug}", headers={**HDR, **auth_hdrs})
            if api_r.status_code == 200:
                lesson_data = api_r.json().get("data", {})
                d["notes"] = lesson_data.get("notes") or lesson_data.get("description", "")
                lesson_id = lesson_data.get("id", "")

                # 获取附件下载链接
                if lesson_id and lesson_data.get("attached_files_count", 0) > 0:
                    af_url = f"{BASE}/api/attached_files?resource_type=lesson&resource_ids[]={lesson_id}"
                    af_r = self.sess.get(af_url, headers={**HDR, **auth_hdrs})
                    if af_r.status_code == 200:
                        af_list = af_r.json().get("data", [])
                        self.log(f"  📦 找到 {len(af_list)} 个附件")
                        for af in af_list:
                            if not isinstance(af, dict): continue
                            af_id = af.get("id", "")
                            file_info = af.get("file", {})
                            fname = file_info.get("filename", "") or af.get("name", "file")
                            ext = file_info.get("extension", "")
                            # 获取签名下载 URL
                            if af_id:
                                try:
                                    dl_r = self.sess.get(
                                        f"{BASE}/api/attached_files/downloads/{af_id}",
                                        headers={**HDR, **auth_hdrs})
                                    if dl_r.status_code == 200:
                                        signed_url = dl_r.json().get("meta", {}).get("url", "")
                                        if signed_url:
                                            d["dl_urls"].append((fname, signed_url))
                                            self.log(f"    ✓ {fname} ({file_info.get('byte_size',0)//1048576}MB)")
                                except: pass

                # 尝试获取视频详情（含 Vimeo hash）
                vid_id = lesson_data.get("premium_video_id") or lesson_data.get("free_video_id")
                if vid_id:
                    try:
                        vr = self.sess.get(f"{BASE}/api/videos/{vid_id}", headers={**HDR, **auth_hdrs})
                        if vr.status_code == 200:
                            vdata = vr.json().get("data", vr.json())
                            if isinstance(vdata, dict):
                                vim_id = str(vdata.get("vimeo_id", "") or vdata.get("vimeoId", "") or "")
                                if vim_id and not d["vim_id"]:
                                    d["vim_id"] = vim_id
                                h = vdata.get("hash", "") or vdata.get("h", "")
                                if h and vim_id and not d["vim_url"]:
                                    d["vim_url"] = f"https://player.vimeo.com/video/{vim_id}?h={h}"
                    except: pass
        except: pass

        # title
        h1 = soup.find("h1")
        if h1: d["title"] = h1.get_text(strip=True)

        # ── Vimeo from iframes ──
        for ifr in soup.find_all("iframe"):
            src = ifr.get("src","")
            if "vimeo" in src:
                d["vim_url"] = src
                m = re.search(r"/video/(\d+)", src)
                if m: d["vim_id"] = m.group(1)

        # ── Vimeo from script tags ──
        for sc in soup.find_all("script"):
            txt = sc.string or ""
            # config URL
            m = re.search(r'"config_url"\s*:\s*"([^"]+)"', txt)
            if m:
                d["vim_cfg"] = m.group(1).replace("\\u0026","&").replace("\\/","/")
            # vimeo ID (must be > 5 digits to distinguish from internal proko id)
            for pat in [r'"vimeoId"\s*:\s*"?(\d{6,})"?', r'"video_id"\s*:\s*"?(\d{6,})"?',
                        r'player\.vimeo\.com/video/(\d+)']:
                m = re.search(pat, txt)
                if m and not d["vim_id"]: d["vim_id"] = m.group(1)
            # player URL with hash
            m = re.search(r'(https?://player\.vimeo\.com/video/\d+\?h=[a-z0-9]+)', txt)
            if m and not d["vim_url"]: d["vim_url"] = m.group(1)
            # __NEXT_DATA__ (JS assignment style)
            if "__NEXT_DATA__" in txt:
                try:
                    jm = re.search(r"__NEXT_DATA__\s*=\s*({.+})", txt, re.DOTALL)
                    if jm: self._parse_next(json.loads(jm.group(1)), d)
                except Exception: pass

        # __NEXT_DATA__ (Next.js JSON script tag)
        nd_tag = soup.find("script", id="__NEXT_DATA__")
        if nd_tag and nd_tag.string:
            try:
                self._parse_next(json.loads(nd_tag.string), d)
            except Exception: pass

        # Vimeo fallback: scan full HTML
        if not d["vim_id"]:
            m = re.search(r'player\.vimeo\.com/video/(\d+)', raw)
            if m: d["vim_id"] = m.group(1)

        # Vimeo hash fallback: 从全文搜索 hash（私有视频需要 hash 才能获取 config）
        if d["vim_id"] and not d.get("vim_url"):
            vid = d["vim_id"]
            # 模式1: player URL with hash
            m = re.search(rf'player\.vimeo\.com/video/{vid}\?h=([a-zA-Z0-9]+)', raw)
            if not m:  # 模式2: 转义格式
                m = re.search(rf'player\.vimeo\.com(?:\\?/|/)video(?:\\?/|/){vid}\?h=([a-zA-Z0-9]+)', raw)
            if not m:  # 模式3: JSON 中 "hash":"xxx" 靠近 vimeoId
                m = re.search(rf'"(?:hash|h)"\s*:\s*"([a-f0-9]{{6,}})"', raw)
            if m:
                d["vim_url"] = f"https://player.vimeo.com/video/{vid}?h={m.group(1)}"
                self.log(f"  🔑 找到Vimeo hash: {m.group(1)[:8]}...")

        # ── notes ──
        # 回退逻辑，如果在 API 没截取到，使用 HTML 的 fallback
        if not d["notes"]:
            body = soup.get_text("\n", strip=True)
            nm = re.search(r"LESSON\s+NOTES?\s*\n(.*?)(?=\nDOWNLOADS|\nCOMMENTS|$)", body, re.DOTALL)
            if nm: d["notes"] = nm.group(1).strip()

        # ── download links from <a> tags (捕获所有文件链接，不限格式) ──
        _web_exts = {'.html','.htm','.php','.asp','.aspx','.jsp','.css','.js'}
        for a in soup.find_all("a", href=True):
            href = a["href"]
            path_part = urlparse(href).path
            _, ext = os.path.splitext(path_part)
            if ext and ext.lower() not in _web_exts:
                full = urljoin(BASE, href)
                if full not in {u for _,u in d["dl_urls"]}:
                    d["dl_urls"].append((a.get_text(strip=True) or os.path.basename(path_part), full))
        # signed URLs in raw HTML (捕获所有带扩展名的签名链接)
        for m in re.finditer(r'href="(https?://[^"]+\.\w{2,10}(?:\?[^"]*)?)"', raw, re.I):
            u = html_mod.unescape(m.group(1))
            path_part = urlparse(u).path
            _, ext = os.path.splitext(path_part)
            if ext and ext.lower() not in _web_exts:
                if not any(x[1]==u for x in d["dl_urls"]):
                    d["dl_urls"].append((unquote(os.path.basename(path_part)), u))

        # ── comments ──
        body_fallback = soup.get_text("\n", strip=True)
        cm = re.search(r"COMMENTS\s*\n(.+)", body_fallback, re.DOTALL)
        if cm:
            for part in re.split(r"\n(?=\w[^\n]*\n•\n)", cm.group(1)):
                ls = [l.strip() for l in part.strip().split("\n") if l.strip()]
                if len(ls) < 3: continue
                author = ls[0]
                if author in ("Write a post","Newest","Load More","Reply","Share"): continue
                tl = [l for l in ls[1:] if l not in ("•","Reply","Share","Load More")
                      and not re.match(r"^\d+(mo|yr|[mhdwy])?$", l)]
                if tl: d["comments"].append({"author":author, "text":"\n".join(tl)})

        return d, raw

    def _parse_next(self, nd, d):
        try:
            p = nd.get("props",{}).get("pageProps",{})
            les = p.get("lesson", p)
            d["title"] = les.get("title","") or d["title"]
            d["notes"] = les.get("notes","") or d["notes"]
            v = les.get("video",{})
            if isinstance(v, dict):
                vid = str(v.get("vimeoId",""))
                if vid: d["vim_id"] = vid
                h = v.get("hash","") or v.get("h","")
                if h and vid: d["vim_url"] = f"https://player.vimeo.com/video/{vid}?h={h}"
            for dl in les.get("downloads",[]):
                d["dl_urls"].append((dl.get("name","file"), dl.get("url","")))
        except Exception: pass

    # ═══════════════════════════════════════════════════════════
    #  Vimeo config → 字幕 + 视频
    # ═══════════════════════════════════════════════════════════
    def _vimeo_config(self, d, raw):
        cfg = None
        # A: direct config URL from page
        cu = d.get("vim_cfg")
        if cu: cfg = self._vim_json(cu)
        # B: player page → parse embedded config
        if not cfg and d.get("vim_url"):
            cfg = self._vim_page(d["vim_url"])
        # C: construct with just ID
        if not cfg and d.get("vim_id"):
            vid = d["vim_id"]
            for u in [f"https://player.vimeo.com/video/{vid}/config",
                      f"https://player.vimeo.com/video/{vid}"]:
                cfg = self._vim_page(u)
                if cfg: break
        return cfg or {}

    def _vim_json(self, url):
        try:
            r = self.sess.get(url, timeout=20,
                              headers={**HDR, "Referer":BASE+"/", "Origin":BASE})
            if r.status_code == 200: return r.json()
        except Exception: pass
        return None

    def _vim_page(self, url):
        try:
            r = self.sess.get(url, timeout=20,
                              headers={**HDR, "Referer":BASE+"/", "Origin":BASE})
            if r.status_code != 200: return None
            txt = r.text
            # embedded config
            for pat in [r'var\s+config\s*=\s*({.+?});\s*(?:if|var|window|\n)',
                        r'window\.playerConfig\s*=\s*({.*?})(?:;|</s)']:
                m = re.search(pat, txt, re.DOTALL)
                if m:
                    try: return json.loads(m.group(1))
                    except: continue
            # whole response is JSON
            try: return json.loads(txt)
            except: pass
        except Exception: pass
        return None

    def _pick_sub(self, cfg, zh_first=True):
        tracks = cfg.get("request",{}).get("text_tracks",[])
        if not tracks: return None
        pri = (ZH_CODES+EN_CODES) if zh_first else (EN_CODES+ZH_CODES)
        tmap = {}
        for t in tracks:
            lang, url = t.get("lang",""), t.get("url","")
            if url and lang:
                if not url.startswith("http"): url = "https://vimeocdn.com" + url
                tmap[lang] = url; tmap[lang.lower()] = url
        for code in pri:
            if code in tmap: return (code, tmap[code])
            if code.lower() in tmap: return (code.lower(), tmap[code.lower()])
        # partial
        for code in pri:
            for k,v in tmap.items():
                if k.lower().startswith(code.lower()): return (k, v)
        if tmap:
            k = next(iter(tmap)); return (k, tmap[k])
        return None

    def _pick_video(self, cfg):
        prog = cfg.get("request",{}).get("files",{}).get("progressive",[])
        if prog:
            prog.sort(key=lambda x: x.get("height",0), reverse=True)
            return prog[0].get("url")
        return None

    # ═══════════════════════════════════════════════════════════
    #  Notes → HTML
    # ═══════════════════════════════════════════════════════════
    def _save_notes_html(self, title, notes, path):
        if not notes: return False
        try:
            with open(path, "w", encoding="utf-8") as f:
                f.write(f"<!DOCTYPE html><html><head><meta charset=\"utf-8\">\n")
                f.write(f"<title>{self._esc(title)}</title><style>body{{font-family:Georgia,serif;max-width:800px;margin:40px auto;\n")
                f.write(f"padding:20px;line-height:1.8}}h1{{border-bottom:2px solid #e74c3c;padding-bottom:10px}}</style>\n")
                f.write(f"</head><body><h1>{self._esc(title)}</h1><h2>LESSON NOTES</h2>\n")
                f.write(f"<p>{notes.replace(chr(10),'<br>')}</p></body></html>")
            return True
        except Exception as e:
            self.log(f"  ⚠ 保存HTML失败: {e}")
            return False

    @staticmethod
    def _esc(s):
        return s.replace("&","&amp;").replace("<","&lt;").replace(">","&gt;")

    # ═══════════════════════════════════════════════════════════
    #  处理单个课时
    # ═══════════════════════════════════════════════════════════
    def _check_all_done(self, file_prefix, ldir, opts):
        """预检查: 该课时是否所有需要的文件都已下载完毕
        课程结构规律:
        - 有字幕(SRT) → 必然有视频
        - 没视频没字幕 → 必然有其他文件(一般是压缩包)
        """
        # 列出该课时前缀的所有已有文件
        existing = []
        if os.path.isdir(ldir):
            existing = [f for f in os.listdir(ldir) if f.startswith(file_prefix)]

        if not existing:
            return False  # 什么都没下过，肯定不能跳过

        has_srt = any(f.endswith('_subtitle.srt') for f in existing)
        has_video = any(f.endswith('_video.mp4') and
                        os.path.getsize(os.path.join(ldir, f)) > 1000
                        for f in existing)
        # 实质内容文件 = 排除 _subtitle.srt / _video.mp4 / _notes.html 之外的文件
        other_files = [f for f in existing
                      if not f.endswith('_subtitle.srt')
                      and not f.endswith('_video.mp4')
                      and not f.endswith('_notes.html')]

        # ── 判断: 这是视频课还是非视频课 ──
        is_video_lesson = has_srt or has_video  # 有任一则为视频课

        if is_video_lesson:
            # 视频课: 需要 srt + video 都齐
            if opts.get("video") and not has_video:
                return False  # 视频没下完
            if not has_srt:
                return False  # 字幕没下完
            # 如果还勾了"其他文件"，视频课也可能有附件，无法预判数量
            if opts.get("other_files"):
                return False  # 保守起见，让它去解析
            return True  # 视频课: srt + video 齐全，且不需要其他文件
        else:
            # 非视频课(只有压缩包等)
            # 必须有实质内容文件(zip等)才算完成，只有 notes.html 不算
            if not other_files:
                return False  # 没有任何实质内容文件，需要下载
            # 有实质文件了，但如果勾了"其他文件"选项，无法确认是否全部下完
            if opts.get("other_files"):
                return False  # 保守，让它解析确认
            return True  # 有实质文件且不需要额外下载

    def process(self, idx, total, title, url, opts, done=None):
        """处理单个课时，返回 (skipped_all, failed_list)
        skipped_all: True 表示该课时全部已下载，直接跳过
        failed_list: [(课时名, 文件类型/文件名)] 失败的文件列表
        """
        failed = []
        if self.stop: return False, failed
        self.log(f"\n{'━'*50}")
        self.log(f"📖 [{done or idx}/{total}] {title}")
        self._prog((done or idx) - 0.5, total)

        # 改为以课时命名的前缀
        file_prefix = f"{idx:03d}_{safe_fn(title)}"
        
        # 主目录：所有的视频, SRT, HTML 都在这一层（不再建立二级 materials）
        ldir = self.out
        os.makedirs(ldir, exist_ok=True)

        # ── 预检查: 如果所有文件都已存在，直接跳过，不发任何请求 ──
        if self._check_all_done(file_prefix, ldir, opts):
            self.log(f"  ⏭ 该课时所有文件已下载完毕，跳过")
            self._prog(done or idx, total)
            return True, failed

        # 随机延时防封 (30-60秒)
        delay = random.uniform(30, 60)
        self.log(f"  ⏳ 随机延时 {delay:.0f} 秒...")
        time.sleep(delay)

        # parse page
        try:
            d, raw = self._parse_page(url)
        except Exception as e:
            self.log(f"  ✗ 页面加载失败: {e}")
            failed.append((title, "页面加载"))
            return False, failed
            
        real_title = d.get("title") or title
        self.log(f"  Vimeo ID: {d.get('vim_id','未找到')}")

        # Vimeo config
        vcfg = {}
        if d.get("vim_id") or d.get("vim_url"):
            self.log("  🔗 获取Vimeo配置...")
            # 请求视频信息前短暂延时
            time.sleep(random.uniform(5, 15))
            vcfg = self._vimeo_config(d, raw)
            tracks = vcfg.get("request",{}).get("text_tracks",[])
            self.log(f"  {'✓' if tracks else '⚠'} 字幕轨道: {len(tracks)} 条"
                     + (f" ({', '.join(t.get('lang','?') for t in tracks)})" if tracks else ""))

        # ── 1. SUBTITLE (仅存放 SRT，不保存原始 VTT) ──
        srt_name = f"{file_prefix}_subtitle.srt"
        srt_path = os.path.join(ldir, srt_name)
        if not os.path.exists(srt_path):
            picked = self._pick_sub(vcfg, opts.get("prefer_zh", True))
            if picked:
                lang, sub_url = picked
                self.log(f"  ⬇ 字幕 [{lang}]...")
                try:
                    time.sleep(random.uniform(3, 8))
                    r = self.sess.get(sub_url, timeout=30,
                                      headers={**HDR, "Referer":"https://player.vimeo.com/"})
                    r.raise_for_status()
                    srt = vtt_to_srt(r.text)
                    with open(srt_path, "w", encoding="utf-8") as f: f.write(srt)
                    self.log(f"  ✓ 字幕: {srt_name}")
                except Exception as e:
                    self.log(f"  ✗ 字幕下载失败: {e}")
                    failed.append((title, "字幕 SRT"))
            else:
                self.log("  ⚠ 未找到可用字幕")
        else:
            self.log("  ⏭ 字幕已存在")

        # ── 2. VIDEO ──
        if opts.get("video"):
            vpath = os.path.join(ldir, f"{file_prefix}_video.mp4")
            if not (os.path.exists(vpath) and os.path.getsize(vpath) > 1000):
                ok = False
                mp4s = [(n,u) for n,u in d.get("dl_urls",[]) if ".mp4" in u.lower()]
                if mp4s:
                    name, mp4u = mp4s[0]
                    self.log(f"  ⬇ 视频(下载区): {name[:50]}")
                    time.sleep(random.uniform(10, 20))
                    ok = self._dl(mp4u, vpath, "视频")
                if not ok and vcfg:
                    vu = self._pick_video(vcfg)
                    if vu:
                        self.log("  ⬇ 视频(Vimeo)...")
                        time.sleep(random.uniform(10, 20))
                        ok = self._dl(vu, vpath, "视频")
                if not ok:
                    self.log("  ⚠ 未找到视频下载链接")
                    failed.append((title, "视频 MP4"))
            else:
                self.log("  ⏭ 视频已存在")

        # ── 2.5 OTHER FILES (非视频附件: zip/psd/jpg/png/pdf/txt 等) ──
        if opts.get("other_files"):
            other_files = [(n, u) for n, u in d.get("dl_urls", [])
                           if not re.search(r'\.mp4(\?|$)', u, re.I)]
            if other_files:
                self.log(f"  📦 找到 {len(other_files)} 个非视频文件")
                for fname, furl in other_files:
                    if self.stop: break
                    # 从 URL 中提取原始文件名 (保留原始命名)
                    url_fname = unquote(os.path.basename(urlparse(furl).path))
                    # 优先用 URL 文件名（更准确含扩展名），否则用链接文本
                    actual_name = url_fname if url_fname and '.' in url_fname else fname
                    # 组合: 编号前缀 + 原始文件名
                    out_name = f"{file_prefix}_{safe_fn(actual_name, mx=120)}"
                    # 确保扩展名正确
                    if '.' in actual_name:
                        ext = actual_name.rsplit('.', 1)[-1].lower()
                        if not out_name.lower().endswith(f'.{ext}'):
                            out_name = f"{out_name}.{ext}"
                    out_path = os.path.join(ldir, out_name)
                    if os.path.exists(out_path) and os.path.getsize(out_path) > 100:
                        self.log(f"  ⏭ 已存在: {out_name}")
                        continue
                    self.log(f"  ⬇ 附件: {actual_name}")
                    time.sleep(random.uniform(5, 15))
                    if not self._dl(furl, out_path, actual_name):
                        failed.append((title, f"附件: {actual_name}"))
            else:
                self.log("  ⚠ 未找到非视频附件")

        # ── 3. NOTES → HTML 纯净版 ──
        if opts.get("notes") and d.get("notes"):
            html_p = os.path.join(ldir, f"{file_prefix}_notes.html")
            if not os.path.exists(html_p):
                self._save_notes_html(real_title, d["notes"], html_p)
                self.log(f"  ✓ 笔记HTML: {os.path.basename(html_p)}")

        self._prog(done or idx, total)
        self.log(f"  ✅ 完成")
        return False, failed

    # ═══════════════════════════════════════════════════════════
    #  批量执行
    # ═══════════════════════════════════════════════════════════
    def run(self, lessons, opts):
        n = len(lessons)
        self.log(f"\n🚀 开始下载 {n} 个课时...")
        all_failed = []      # [(课时名, 文件类型)]
        skipped_count = 0    # 已完成直接跳过的课时数
        processed_count = 0  # 实际处理的课时数
        error_count = 0      # 处理异常的课时数

        for done, (idx, t, u) in enumerate(lessons, 1):
            if self.stop:
                self.log("\n⛔ 用户停止"); break
            try:
                skipped, fails = self.process(idx, n, t, u, opts, done)
                if skipped:
                    skipped_count += 1
                else:
                    processed_count += 1
                all_failed.extend(fails)
            except InterruptedError:
                self.log("\n⛔ 用户停止"); break
            except Exception as e:
                self.log(f"  ✗ 失败: {e}")
                all_failed.append((t, f"异常: {e}"))
                error_count += 1
                continue

        # ═══════════════════════════════════════════════════════
        #  最终汇总报告
        # ═══════════════════════════════════════════════════════
        self.log(f"\n{'━'*50}")
        self.log(f"{'═'*50}")
        self.log(f"📊 下载完成 — 最终汇总报告")
        self.log(f"{'═'*50}")
        self.log(f"  📁 输出目录: {self.out}")
        self.log(f"  📚 总课时数: {n}")
        self.log(f"  ⏭ 已完成跳过: {skipped_count}")
        self.log(f"  ✅ 本次处理: {processed_count}")
        if error_count:
            self.log(f"  💥 处理异常: {error_count}")

        if all_failed:
            self.log(f"\n  ❌ 下载失败: {len(all_failed)} 个文件")
            self.log(f"  {'─'*40}")
            for lesson_name, file_type in all_failed:
                self.log(f"    ✗ [{lesson_name}] → {file_type}")
            self.log(f"  {'─'*40}")
            self.log(f"  ⚠️ 请稍后重新运行以补下上述失败的文件！")
        else:
            self.log(f"\n  🎉 全部下载成功，无失败项！")

        self.log(f"{'═'*50}")
        self._prog(n, n)


# ═══════════════════════════════════════════════════════════════
#  GUI
# ═══════════════════════════════════════════════════════════════
class App(tk.Tk):
    # 配置文件路径: 与脚本同目录
    _CFG_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "proko_downloader_config.json")

    def __init__(self):
        super().__init__()
        self.title("Proko 课程下载器")
        self.geometry("880x800")
        self.minsize(720, 600)
        self.configure(bg="#f0f0f0")
        self.dl = None; self._thread = None
        self.lvars = []  # (BooleanVar, title, url)
        self.cname = ""
        self._build()
        self._load_cfg()  # 恢复上次保存的设置

    def _build(self):
        sty = ttk.Style(); sty.theme_use("clam")
        sty.configure("TLabelframe.Label", font=("",11,"bold"))
        pad = dict(padx=10, pady=4)

        # ── top: URL + files ──
        ft = ttk.LabelFrame(self, text="📋 基本设置"); ft.pack(fill="x", **pad)
        for r, (lbl, default, browse_fn) in enumerate([
            ("课程首课URL:", "", None),
            ("Cookie文件:", "cookies.json", self._br_cookie),
            ("输出目录:", os.path.expanduser("~/Downloads/Proko"), self._br_out),
        ]):
            ttk.Label(ft, text=lbl).grid(row=r, column=0, sticky="w", padx=5, pady=3)
            e = ttk.Entry(ft, width=62)
            e.insert(0, default)
            e.grid(row=r, column=1, sticky="ew", padx=5, pady=3)
            setattr(self, f"_e{r}", e)
            if browse_fn:
                ttk.Button(ft, text="浏览", command=browse_fn).grid(row=r, column=2, padx=5)
            elif r == 0:
                ttk.Button(ft, text="粘贴", command=lambda: (self._e0.delete(0,"end"), self._e0.insert(0, self.clipboard_get()))).grid(row=r, column=2, padx=5)
        ft.columnconfigure(1, weight=1)

        # ── options ──
        fo = ttk.LabelFrame(self, text="⚙️ 下载选项"); fo.pack(fill="x", **pad)
        self.v_vid = tk.BooleanVar(value=True)
        self.v_sub = tk.BooleanVar(value=True)
        self.v_note = tk.BooleanVar(value=True)
        self.v_comm = tk.BooleanVar(value=True)
        self.v_other = tk.BooleanVar(value=False)
        self.v_zh = tk.BooleanVar(value=True)
        row1 = ttk.Frame(fo); row1.pack(fill="x", padx=5, pady=5)
        ttk.Checkbutton(row1, text="📹 视频", variable=self.v_vid).pack(side="left", padx=10)
        cb_sub = ttk.Checkbutton(row1, text="💬 字幕 (始终开启)", variable=self.v_sub)
        cb_sub.pack(side="left", padx=10); cb_sub.configure(state="disabled")
        ttk.Checkbutton(row1, text="📝 笔记内容(HTML)", variable=self.v_note).pack(side="left", padx=10)
        ttk.Checkbutton(row1, text="📦 其他文件(非视频)", variable=self.v_other).pack(side="left", padx=10)
        row2 = ttk.Frame(fo); row2.pack(fill="x", padx=5, pady=(0,5))
        ttk.Label(row2, text="字幕语言:").pack(side="left", padx=5)
        ttk.Radiobutton(row2, text="🇨🇳 中文优先", variable=self.v_zh, value=True).pack(side="left", padx=5)
        ttk.Radiobutton(row2, text="🇬🇧 英文优先", variable=self.v_zh, value=False).pack(side="left", padx=5)

        # ── lesson list ──
        fl = ttk.LabelFrame(self, text="📚 课程列表"); fl.pack(fill="both", expand=True, **pad)
        br = ttk.Frame(fl); br.pack(fill="x", padx=5, pady=5)
        self.btn_fetch = ttk.Button(br, text="🔍 获取课程列表", command=self._fetch)
        self.btn_fetch.pack(side="left", padx=5)
        ttk.Button(br, text="全选", command=lambda: [v.set(True) for v,_,_,_ in self.lvars]).pack(side="left", padx=5)
        ttk.Button(br, text="取消", command=lambda: [v.set(False) for v,_,_,_ in self.lvars]).pack(side="left", padx=5)
        self.lbl_cnt = ttk.Label(br, text=""); self.lbl_cnt.pack(side="right", padx=10)

        lc = ttk.Frame(fl); lc.pack(fill="both", expand=True, padx=5, pady=(0,5))
        self.cv = tk.Canvas(lc, bg="white", highlightthickness=1, highlightbackground="#ccc")
        sb = ttk.Scrollbar(lc, orient="vertical", command=self.cv.yview)
        self.frm_ls = ttk.Frame(self.cv)
        self.frm_ls.bind("<Configure>", lambda e: self.cv.configure(scrollregion=self.cv.bbox("all")))
        self.cv.create_window((0,0), window=self.frm_ls, anchor="nw")
        self.cv.configure(yscrollcommand=sb.set)
        self.cv.pack(side="left", fill="both", expand=True); sb.pack(side="right", fill="y")
        self.cv.bind_all("<MouseWheel>", lambda e: self.cv.yview_scroll(-1*(e.delta//120), "units"))

        # ── controls ──
        fc = ttk.Frame(self); fc.pack(fill="x", **pad)
        self.btn_go = ttk.Button(fc, text="▶ 开始下载", command=self._start)
        self.btn_go.pack(side="left", padx=5)
        self.btn_stop = ttk.Button(fc, text="⏹ 停止", command=self._stop_dl, state="disabled")
        self.btn_stop.pack(side="left", padx=5)
        self.prog = ttk.Progressbar(fc, mode="determinate", length=300)
        self.prog.pack(side="left", padx=10, fill="x", expand=True)
        self.lbl_prog = ttk.Label(fc, text="就绪"); self.lbl_prog.pack(side="right", padx=5)

        # ── log ──
        flg = ttk.LabelFrame(self, text="📋 日志"); flg.pack(fill="both", expand=True, **pad)
        self.txt = scrolledtext.ScrolledText(flg, height=10, font=("Menlo",10),
            wrap="word", bg="#1e1e1e", fg="#d4d4d4", insertbackground="white")
        self.txt.pack(fill="both", expand=True, padx=5, pady=5)

    # ── 配置保存/恢复 ──
    def _save_cfg(self):
        """保存当前设置到配置文件"""
        cfg = {
            "url": self._e0.get().strip(),
            "cookie": self._e1.get().strip(),
            "output": self._e2.get().strip(),
            "video": self.v_vid.get(),
            "notes": self.v_note.get(),
            "other_files": self.v_other.get(),
            "prefer_zh": self.v_zh.get(),
        }
        try:
            with open(self._CFG_FILE, "w", encoding="utf-8") as f:
                json.dump(cfg, f, ensure_ascii=False, indent=2)
        except Exception:
            pass  # 保存失败不影响使用

    def _load_cfg(self):
        """从配置文件恢复上次的设置"""
        if not os.path.exists(self._CFG_FILE):
            return
        try:
            with open(self._CFG_FILE, "r", encoding="utf-8") as f:
                cfg = json.load(f)
            # 恢复输入框
            for idx, key in enumerate(["url", "cookie", "output"]):
                val = cfg.get(key, "")
                if val:
                    entry = getattr(self, f"_e{idx}")
                    entry.delete(0, "end")
                    entry.insert(0, val)
            # 恢复选项
            if "video" in cfg: self.v_vid.set(cfg["video"])
            if "notes" in cfg: self.v_note.set(cfg["notes"])
            if "other_files" in cfg: self.v_other.set(cfg["other_files"])
            if "prefer_zh" in cfg: self.v_zh.set(cfg["prefer_zh"])
        except Exception:
            pass  # 配置损坏不影响使用

    # ── helpers ──
    def _br_cookie(self):
        p = filedialog.askopenfilename(filetypes=[("JSON","*.json"),("All","*.*")])
        if p: self._e1.delete(0,"end"); self._e1.insert(0,p)
    def _br_out(self):
        p = filedialog.askdirectory()
        if p: self._e2.delete(0,"end"); self._e2.insert(0,p)

    def log(self, m):
        if m.startswith("\r"):
            def _u():
                self.txt.delete("end-2l linestart","end-1l lineend")
                self.txt.insert("end", m.lstrip("\r")+"\n"); self.txt.see("end")
            self.after(0, _u)
        else:
            self.after(0, lambda: (self.txt.insert("end", m+"\n"), self.txt.see("end")))

    def _uprog(self, cur, tot):
        def _u():
            if tot > 0:
                pct = cur*100/tot
                self.prog["value"] = pct
                self.lbl_prog["text"] = f"{int(cur)}/{tot} ({pct:.0f}%)"
        self.after(0, _u)

    # ── fetch lessons ──
    def _fetch(self):
        url = self._e0.get().strip()
        ck = self._e1.get().strip()
        if not url: messagebox.showwarning("提示","请输入课程首课URL"); return
        if not os.path.exists(ck): messagebox.showwarning("提示",f"Cookie文件不存在:\n{ck}"); return
        self._save_cfg()  # 保存当前设置
        self.btn_fetch["state"] = "disabled"
        def _w():
            try:
                dl = Downloader(ck, "", log_fn=self.log)
                self.cname, lessons = dl.fetch_lessons(url)
                def _upd():
                    for w in self.frm_ls.winfo_children(): w.destroy()
                    self.lvars.clear()
                    for i,(t,u) in enumerate(lessons,1):
                        v = tk.BooleanVar(value=True)
                        ttk.Checkbutton(self.frm_ls, text=f"{i:03d}  {t}", variable=v).pack(anchor="w", padx=5, pady=1)
                        self.lvars.append((v,i,t,u))
                    self.lbl_cnt["text"] = f"共 {len(lessons)} 课"
                    self.btn_fetch["state"] = "normal"
                self.after(0, _upd)
            except Exception as e:
                self.log(f"✗ 获取失败: {e}")
                self.after(0, lambda: self.btn_fetch.configure(state="normal"))
        threading.Thread(target=_w, daemon=True).start()

    # ── start download ──
    def _start(self):
        if not self.lvars: messagebox.showwarning("提示","请先获取课程列表"); return
        sel = [(i,t,u) for v,i,t,u in self.lvars if v.get()]
        if not sel: messagebox.showwarning("提示","请至少选择一个课时"); return
        self._save_cfg()  # 保存当前设置
        ck = self._e1.get().strip()
        ob = self._e2.get().strip()
        od = os.path.join(ob, safe_fn(self.cname or "Proko_Course"))
        os.makedirs(od, exist_ok=True)
        opts = {"video":self.v_vid.get(), "subtitle":True,
                "notes":self.v_note.get(), "comments":self.v_comm.get(),
                "other_files":self.v_other.get(),
                "prefer_zh":self.v_zh.get()}
        self.btn_go["state"] = "disabled"; self.btn_stop["state"] = "normal"; self.btn_fetch["state"] = "disabled"
        def _w():
            try:
                self.dl = Downloader(ck, od, log_fn=self.log, prog_fn=self._uprog)
                self.dl.run(sel, opts)
            except Exception as e:
                self.log(f"✗ 异常: {e}")
            finally:
                def _restore():
                    self.btn_go["state"] = "normal"
                    self.btn_stop["state"] = "disabled"
                    self.btn_fetch["state"] = "normal"
                self.after(0, _restore)
        self._thread = threading.Thread(target=_w, daemon=True)
        self._thread.start()

    def _stop_dl(self):
        if self.dl: self.dl.stop = True; self.log("⏳ 正在停止...")


# ═══════════════════════════════════════════════════════════════
if __name__ == "__main__":
    App().mainloop()