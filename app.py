#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
新闻监控 + 企业微信推送 - 云端版
轻量级，无GUI，带健康检查
"""
import os
import sys
import json
import re
import hashlib
import time
import threading
import logging
from datetime import datetime, date, timedelta
from urllib.parse import urljoin
from http.server import HTTPServer, BaseHTTPRequestHandler
import warnings
warnings.filterwarnings("ignore")

import requests
from bs4 import BeautifulSoup

try:
    import urllib3
    urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)
except:
    pass

# ============================================================
# 配置
# ============================================================
WEBHOOK_URL = os.environ.get("WECHAT_WEBHOOK_URL", "")
CHECK_INTERVAL = int(os.environ.get("CHECK_INTERVAL", "15"))
PORT = int(os.environ.get("PORT", "8080"))

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
)
log = logging.getLogger("NewsMonitor")

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/125.0.0.0 Safari/537.36",
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
}
SESSION = requests.Session()
SESSION.headers.update(HEADERS)
SESSION.verify = False

# ============================================================
# 工具函数
# ============================================================
def today():
    return date.today()

def clean_text(text):
    if not text:
        return ""
    return re.sub(r'\s+', ' ', text).strip()

def parse_date_ymd(s):
    s = s.strip()
    m = re.match(r'(\d{4})年(\d{1,2})月(\d{1,2})日', s)
    if m: return date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
    m = re.match(r'(\d{4})[-/](\d{1,2})[-/](\d{1,2})', s)
    if m: return date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
    return None

def parse_date_hm(s):
    s = s.strip()
    m = re.match(r'(\d{4})-(\d{1,2})-(\d{1,2})\s+(\d{1,2}):(\d{1,2})', s)
    if m: return datetime(int(m.group(1)), int(m.group(2)), int(m.group(3)), int(m.group(4)), int(m.group(5)))
    m = re.match(r'(\d{4})年(\d{1,2})月(\d{1,2})日\s+(\d{1,2}):(\d{1,2})', s)
    if m: return datetime(int(m.group(1)), int(m.group(2)), int(m.group(3)), int(m.group(4)), int(m.group(5)))
    return None

def parse_relative_time(s):
    s = s.strip()
    now = datetime.now()
    m = re.search(r'(\d+)\s*小时前', s)
    if m: return now - timedelta(hours=int(m.group(1)))
    m = re.search(r'(\d+)\s*分钟前', s)
    if m: return now - timedelta(minutes=int(m.group(1)))
    m = re.search(r'(\d+)\s*秒前', s)
    if m: return now - timedelta(seconds=int(m.group(1)))
    if s == "刚刚": return now
    return None

def parse_hh_mm(s):
    m = re.match(r'(\d{1,2}):(\d{1,2})$', s.strip())
    if m: return datetime.now().replace(hour=int(m.group(1)), minute=int(m.group(2)), second=0, microsecond=0)
    return None

def is_article_today(date_str):
    if not date_str or not date_str.strip(): return False
    ds = date_str.strip()
    if "昨日" in ds: return False
    m = re.search(r'(\d+)\s*天前', ds)
    if m: return int(m.group(1)) == 0
    hhmm = parse_hh_mm(ds)
    if hhmm: return hhmm.date() == today()
    full_dt = parse_date_hm(ds)
    if full_dt: return full_dt.date() == today()
    full_d = parse_date_ymd(ds)
    if full_d: return full_d == today()
    m = re.match(r'(\d{1,2})[-/](\d{1,2})$', ds)
    if m:
        d = date(today().year, int(m.group(1)), int(m.group(2)))
        return d == today()
    rel = parse_relative_time(ds)
    if rel: return rel.date() == today()
    return False

# ============================================================
# 新闻解析器
# ============================================================
class CaixinParser:
    NAME = "财新"
    @staticmethod
    def fetch():
        articles = []
        try:
            resp = SESSION.get("https://china.caixin.com/ups_and_downs/", timeout=15)
            resp.encoding = "utf-8"
            soup = BeautifulSoup(resp.text, "html.parser")
            for dl in soup.select("dl"):
                dd = dl.find("dd")
                if not dd: continue
                a = dd.find("h4")
                if a: a = a.find("a")
                if not a: continue
                title = clean_text(a.get_text())
                href = a.get("href", "")
                if href and not href.startswith("http"): href = urljoin("https://china.caixin.com", href)
                span = dd.find("span")
                pub_date = clean_text(span.get_text()) if span else ""
                if title:
                    aid = href.split("/")[-1].replace(".html", "") if href else hashlib.md5(title.encode()).hexdigest()[:12]
                    articles.append({"id": aid, "title": title, "url": href, "date": pub_date, "summary": "", "source": "财新"})
        except Exception as e:
            log.error(f"[财新] {e}")
        return articles

class ZaobaoParser:
    NAME = "联合早报"
    @staticmethod
    def fetch():
        articles = []
        try:
            resp = SESSION.get("https://www.zaobao.com/news/china", timeout=15)
            resp.encoding = "utf-8"
            soup = BeautifulSoup(resp.text, "html.parser")
            seen = set()
            for a in soup.select("a[href*='/news/china/']"):
                href = a.get("href", "")
                title = clean_text(a.get_text())
                if not title or len(title) < 4 or href in seen: continue
                if href and not href.startswith("http"): href = urljoin("https://www.zaobao.com", href)
                seen.add(href)
                aid = href.split("/")[-1].replace(".html", "") if href else hashlib.md5(title.encode()).hexdigest()[:12]
                articles.append({"id": aid, "title": title, "url": href, "date": "", "summary": "", "source": "联合早报"})
        except Exception as e:
            log.error(f"[联合早报] {e}")
        return articles

class JimuParser:
    NAME = "极目新闻"
    @staticmethod
    def fetch():
        articles = []
        try:
            resp = SESSION.get("https://www.ctdsb.net/c1715.html", timeout=15)
            resp.encoding = "utf-8"
            soup = BeautifulSoup(resp.text, "html.parser")
            for li in soup.select("li.news-item"):
                a = li.find("a")
                if not a: continue
                href = a.get("href", "")
                if href and not href.startswith("http"): href = urljoin("https://www.ctdsb.net", href)
                title_div = li.find("div", class_="title")
                title = clean_text(title_div.get_text()) if title_div else clean_text(a.get("title", "") or a.get_text())
                if not title or len(title) < 4: continue
                time_span = li.find("span", class_="time")
                time_text = clean_text(time_span.get_text()) if time_span else ""
                aid = href.split("/")[-1].replace(".html", "") if href else hashlib.md5(title.encode()).hexdigest()[:12]
                articles.append({"id": aid, "title": title, "url": href, "date": time_text, "summary": "", "source": "极目新闻"})
        except Exception as e:
            log.error(f"[极目新闻] {e}")
        return articles

class ThepaperParser:
    NAME = "澎湃"
    @staticmethod
    def fetch():
        articles = []
        seen = set()
        for ch, cid in {"思想": "25951", "评论": "25450", "社论": "25444"}.items():
            try:
                resp = SESSION.get(f"https://cache.thepaper.cn/contentapi/nodeCont/getByChannelId?channelId={cid}&pageNum=1&pageSize=20", timeout=10)
                data = resp.json()
                if data.get("result") == 0:
                    for item in data.get("data", {}).get("listV2", []):
                        title = clean_text(item.get("name", ""))
                        cont_id = str(item.get("contId", ""))
                        if not title or cont_id in seen: continue
                        seen.add(cont_id)
                        url = f"https://www.thepaper.cn/newsDetail_forward_{cont_id}"
                        pt = item.get("pubTimeLong", "")
                        ds = ""
                        if pt:
                            try: ds = datetime.fromtimestamp(int(pt)/1000).strftime("%Y-%m-%d %H:%M")
                            except: pass
                        articles.append({"id": cont_id, "title": title, "url": url, "date": ds, "summary": "", "source": f"澎湃·{ch}"})
            except Exception as e:
                log.error(f"[澎湃-{ch}] {e}")
        return articles

class InfzmParser:
    NAME = "南方周末"
    @staticmethod
    def fetch():
        articles = []
        try:
            resp = SESSION.get("https://www.infzm.com/contents?term_id=239&page=1&format=json", timeout=10, headers={**HEADERS, "X-Requested-With": "XMLHttpRequest"})
            for item in resp.json().get("contents", []):
                title = clean_text(item.get("title", ""))
                cid = str(item.get("id", ""))
                if not title: continue
                pd = item.get("publish_date", "")
                articles.append({"id": cid, "title": title, "url": f"https://www.infzm.com/contents/{cid}", "date": pd[:16] if pd else "", "summary": "", "source": "南方周末"})
        except Exception as e:
            log.error(f"[南方周末] {e}")
        return articles

class BjdParser:
    NAME = "北京日报"
    @staticmethod
    def fetch():
        articles = []
        try:
            resp = SESSION.get("https://www.bjd.com.cn/app/bbdg/ruiping/", timeout=15)
            resp.encoding = "utf-8"
            soup = BeautifulSoup(resp.text, "html.parser")
            for item in soup.select("div.list-item"):
                a = item.find("a")
                if not a: continue
                href = a.get("href", "")
                title = clean_text(a.get_text())
                if not title or len(title) < 4: continue
                if href and not href.startswith("http"): href = urljoin("https://www.bjd.com.cn", href)
                span = item.find("span")
                time_text = clean_text(span.get_text()) if span else ""
                aid = href.split("/")[-1].replace(".shtml", "") if href else hashlib.md5(title.encode()).hexdigest()[:12]
                articles.append({"id": aid, "title": title, "url": href, "date": time_text, "summary": "", "source": "北京日报"})
        except Exception as e:
            log.error(f"[北京日报] {e}")
        return articles

PARSERS = [CaixinParser, ZaobaoParser, JimuParser, ThepaperParser, InfzmParser, BjdParser]

# ============================================================
# 企业微信推送
# ============================================================
def send_wechat(title, source, url, summary="", date_str=""):
    if not WEBHOOK_URL: return False
    now = datetime.now().strftime("%H:%M:%S")
    content = f"## 📢 新闻提醒\n\n**来源：** {source}\n**标题：** [{title}]({url})\n**时间：** {date_str or '未知'}\n**检测到：** {now}"
    if summary:
        content += f"\n\n> {summary[:100]}"
    try:
        resp = requests.post(WEBHOOK_URL, json={"msgtype": "markdown", "markdown": {"content": content}}, timeout=10)
        ok = resp.json().get("errcode") == 0
        if ok: log.info(f"✅ 推送: [{source}] {title[:30]}")
        return ok
    except Exception as e:
        log.error(f"❌ 推送失败: {e}")
        return False

def send_text(text):
    if not WEBHOOK_URL: return False
    try:
        requests.post(WEBHOOK_URL, json={"msgtype": "text", "text": {"content": text}}, timeout=10)
        return True
    except: return False

# ============================================================
# 监控核心
# ============================================================
class Monitor:
    def __init__(self):
        self.seen = {}
        self.running = False
        self.baseline = False
        self.pushed = 0
        self.start_time = None

    def start(self):
        self.running = True
        self.start_time = datetime.now()
        log.info("🚀 监控启动")
        send_text(f"🚀 监控已启动\n检查间隔: {CHECK_INTERVAL}秒\n{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")
        for p in PARSERS:
            threading.Thread(target=self._loop, args=(p,), daemon=True).start()

    def _loop(self, parser):
        first = True
        while self.running:
            try:
                for art in parser.fetch():
                    if art["id"] not in self.seen.get(parser.NAME, {}):
                        if first:
                            self.seen.setdefault(parser.NAME, {})[art["id"]] = art["title"]
                            continue
                        if not is_article_today(art.get("date", "")):
                            self.seen.setdefault(parser.NAME, {})[art["id"]] = art["title"]
                            continue
                        self.seen.setdefault(parser.NAME, {})[art["id"]] = art["title"]
                        if send_wechat(art["title"], art["source"], art["url"], art.get("summary",""), art.get("date","")):
                            self.pushed += 1
                if first:
                    first = False
                    self.baseline = True
                    total = sum(len(v) for v in self.seen.values())
                    log.info(f"📊 基线完成: {total}篇")
            except Exception as e:
                log.error(f"[{parser.NAME}] {e}")
            for _ in range(CHECK_INTERVAL):
                if not self.running: break
                time.sleep(1)

# ============================================================
# Web健康检查
# ============================================================
monitor = Monitor()

class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        data = {"status": "ok", "running": monitor.running, "baseline": monitor.baseline, "pushed": monitor.pushed, "time": datetime.now().isoformat()}
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(json.dumps(data).encode())
    def log_message(self, *a): pass

# ============================================================
# 主入口
# ============================================================
if __name__ == "__main__":
    if not WEBHOOK_URL:
        log.error("❌ 请设置 WECHAT_WEBHOOK_URL 环境变量")
        sys.exit(1)
    monitor.start()
    log.info(f"🌐 健康检查: http://0.0.0.0:{PORT}")
    HTTPServer(("0.0.0.0", PORT), Handler).serve_forever()
