import os, re, sys, time, ssl, urllib.request, urllib.parse, urllib.error
from playwright.sync_api import sync_playwright

# ક્રોસ-ચેક માટે પહેલા 1 ટેબથી ટેસ્ટ કરીએ છીએ (પછી તમે 2 કે 3 કરી શકો છો)
NUM_TABS = 1

SRV_URL = os.environ.get("SRV_URL", "").strip()
SRV_KEY = os.environ.get("SRV_KEY", "").strip()

if not SRV_URL or not SRV_KEY:
    print("❌ ભૂલ: CircleCI Environment Variables માં SRV_URL અને SRV_KEY સેટ કરેલા નથી!")
    sys.exit(1)

if not SRV_URL.startswith("http://") and not SRV_URL.startswith("https://"):
    SRV_URL = "https://" + SRV_URL
if SRV_URL.startswith("http://"):
    SRV_URL = "https://" + SRV_URL[len("http://"):]

parsed_tmp = urllib.parse.urlparse(SRV_URL)
if not parsed_tmp.path.lower().endswith(".php"):
    base_path = parsed_tmp.path.rstrip("/") + "/ai/save.php"
    SRV_URL = parsed_tmp._replace(path=base_path).geturl()

parsed_srv = urllib.parse.urlparse(SRV_URL)
srv_host = parsed_srv.netloc
srv_base = SRV_URL[:SRV_URL.rfind("/") + 1]

os.makedirs("debug_artifacts", exist_ok=True)

def mask_secret(text):
    text = str(text)
    if SRV_KEY:
        text = text.replace(SRV_KEY, "***")
        text = text.replace(urllib.parse.quote(SRV_KEY, safe=""), "***")
        text = text.replace(urllib.parse.quote_plus(SRV_KEY), "***")
    if SRV_URL:
        text = text.replace(SRV_URL, "***")
    if srv_host:
        text = text.replace(srv_host, "***")
    return text

def pump_wait(pg, ms):
    try:
        if pg and not pg.is_closed():
            pg.wait_for_timeout(ms)
            return
    except Exception:
        pass
    time.sleep(ms / 1000.0)

def safe_screenshot(page, filename):
    if not page:
        return
    path = os.path.join("debug_artifacts", filename)
    try:
        if not page.is_closed():
            page.screenshot(path=path)
            print(f"📸 Screenshot saved: {path}")
    except Exception as e:
        print(f"⚠️ Screenshot ભૂલ: {mask_secret(e)}")

def is_cloudflare_challenge(pg):
    try:
        title = (pg.title() or "").lower()
    except Exception:
        title = ""
    if (
        "just a moment" in title
        or "attention required" in title
        or "sorry, you have been blocked" in title
    ):
        return True
    for fr in pg.frames:
        try:
            frame_url = (fr.url or "").lower()
            sample = (
                fr.evaluate(
                    "document.body ? document.body.innerText.slice(0, 2000) : ''"
                )
                or ""
            ).lower()
        except Exception:
            continue
        if "verify you are human" in sample or "sorry, you have been blocked" in sample:
            return True
        if "challenges.cloudflare.com" in frame_url and (
            "cloudflare" in sample or "verify" in sample
        ):
            return True
    return False

ssl_ctx = ssl._create_unverified_context()
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"

# હાલનો પબ્લિક IP ચેક કરવા માટે
try:
    ip_req = urllib.request.Request("https://api.ipify.org", headers={"User-Agent": UA})
    with urllib.request.urlopen(ip_req, timeout=10) as ip_resp:
        print(f"🌍 હાલનો Runner IP: {ip_resp.read().decode().strip()}")
except Exception:
    pass

test_url = f"{srv_base}get_prompt.php?key={urllib.parse.quote(SRV_KEY)}&_={int(time.time())}"
try:
    req = urllib.request.Request(test_url, headers={"User-Agent": UA})
    with urllib.request.urlopen(req, context=ssl_ctx, timeout=25) as resp:
        resp.read()
        print(f"✅ સર્વર ડાયરેક્ટ ટેસ્ટ સફળ! HTTP {resp.status}")
except Exception as e:
    print(f"❌ સર્વર કનેક્શન ભૂલ: {type(e).__name__}: {mask_secret(e)}")

exit_code = 0

with sync_playwright() as p:
    browser = p.chromium.launch(
        channel="chrome",
        headless=False,
        args=[
            "--no-sandbox",
            "--ignore-certificate-errors",
            "--disable-blink-features=AutomationControlled",
            "--autoplay-policy=no-user-gesture-required",
            "--disable-background-timer-throttling",
            "--disable-backgrounding-occluded-windows",
            "--disable-renderer-backgrounding",
        ],
    )

    context = browser.new_context(
        ignore_https_errors=True,
        viewport={"width": 1280, "height": 800},
        locale="en-IN",
        timezone_id="Asia/Kolkata",
    )

    def proxy_to_server(route):
        request = route.request
        origin = request.headers.get("origin") or "*"
        req_headers = request.headers.get("access-control-request-headers") or "*"

        if request.method == "OPTIONS":
            route.fulfill(
                status=204,
                headers={
                    "Access-Control-Allow-Origin": origin,
                    "Access-Control-Allow-Methods": "GET, POST, OPTIONS",
                    "Access-Control-Allow-Headers": req_headers,
                },
            )
            return

        try:
            post_data = request.post_data_buffer
            if post_data is None and request.method in ("POST", "PUT", "PATCH"):
                post_data = b""

            headers = {"User-Agent": UA}
            ct = request.headers.get("content-type")
            if ct:
                headers["Content-Type"] = ct

            up_req = urllib.request.Request(
                request.url,
                data=post_data,
                headers=headers,
                method=request.method,
            )
            with urllib.request.urlopen(up_req, context=ssl_ctx, timeout=45) as resp:
                resp_body = resp.read()
                resp_ct = resp.headers.get("Content-Type", "application/json; charset=utf-8")
                route.fulfill(
                    status=resp.status,
                    headers={
                        "Content-Type": resp_ct,
                        "Access-Control-Allow-Origin": origin,
                    },
                    body=resp_body,
                )
        except urllib.error.HTTPError as e:
            try:
                err_body = e.read()
            except Exception:
                err_body = b""
            route.fulfill(
                status=e.code,
                headers={
                    "Content-Type": "application/json; charset=utf-8",
                    "Access-Control-Allow-Origin": origin,
                },
                body=err_body,
            )
        except Exception as e:
            print(f"⚠️ Proxy ભૂલ: {type(e).__name__}: {mask_secret(e)}")
            route.abort()

    srv_pattern = re.compile(
        rf"^https?://{re.escape(srv_host)}(?::\d+)?/.*",
        re.IGNORECASE,
    )
    context.route(srv_pattern, proxy_to_server)

    def diag_write(text):
        print(text, flush=True)
        try:
            with open(os.path.join("debug_artifacts", "diag.txt"), "a", encoding="utf-8") as f:
                f.write(str(text) + "\n")
        except Exception:
            pass

    def redact_url(url):
        try:
            parsed = urllib.parse.urlparse(str(url))
            qs = []
            for k, v in urllib.parse.parse_qsl(parsed.query, keep_blank_values=True):
                if k.lower() in ("userkey", "key", "api_key", "apikey"):
                    qs.append((k, "***"))
                else:
                    qs.append((k, v))
            clean = parsed._replace(query=urllib.parse.urlencode(qs)).geturl()
        except Exception:
            clean = str(url)
        return mask_secret(clean)

    def interesting_url(url):
        u = str(url).lower()
        return (
            "image-generation.perchance.org" in u
            or srv_host.lower() in u
            or ("perchance.org" in u and "/api/" in u)
        )

    req_start = {}

    def on_request(req):
        try:
            if req.resource_type not in ("xhr", "fetch"):
                return
            url = req.url
            if not interesting_url(url):
                return
            req_start[id(req)] = time.time()
            diag_write(f"➡️ REQ {req.method} {redact_url(url)}")
        except Exception:
            pass

    def on_response(resp):
        try:
            req = resp.request
            url = req.url
            if not interesting_url(url):
                return
            started = req_start.pop(id(req), None)
            dur = f"{time.time() - started:.1f}s" if started else "?s"
            diag_write(f"⬅️ RESP {resp.status} ({dur}) {redact_url(url)}")
        except Exception:
            pass

    def on_request_failed(req):
        try:
            url = req.url
            if not interesting_url(url):
                return
            started = req_start.pop(id(req), None)
            dur = f"{time.time() - started:.1f}s" if started else "?s"
            try:
                failure_text = req.failure or ""
            except Exception:
                failure_text = ""
            diag_write(f"⚠️ REQ FAILED ({dur}) {mask_secret(failure_text)} {redact_url(url)}")
        except Exception:
            pass

    context.on("request", on_request)
    context.on("response", on_response)
    context.on("requestfailed", on_request_failed)

    frames = []
    pages = []

    try:
        for t in range(NUM_TABS):
            pg = context.new_page()
            pages.append(pg)
            print(f"🌐 [Tab {t+1}/{NUM_TABS}] Perchance પેજ ખૂલી રહ્યું છે...")
            try:
                pg.goto(
                    "https://perchance.org/y6cozz7yu8",
                    timeout=60000,
                    wait_until="domcontentloaded",
                )
            except Exception as e:
                print(f"⚠️ [Tab {t+1}] પેજ ખૂલવામાં ભૂલ: {mask_secret(e)}")
                safe_screenshot(pg, f"tab{t+1}-goto-error.png")
                continue

            tf = None
            for _ in range(35):
                if is_cloudflare_challenge(pg):
                    print("🛑 Cloudflare challenge/captcha દેખાય છે!")
                    safe_screenshot(pg, "challenge.png")
                    exit_code = 2
                    break
                for fr in pg.frames:
                    try:
                        if fr.locator("#srvUrl").count() > 0:
                            tf = fr
                            break
                    except Exception:
                        pass
                if tf or exit_code == 2:
                    break
                pump_wait(pg, 1000)

            if exit_code == 2:
                break

            if not tf:
                print(f"⚠️ [Tab {t+1}] ફ્રેમ ન મળી, આગળ વધીએ...")
                safe_screenshot(pg, f"tab{t+1}-no-frame.png")
                continue

            try:
                tf.evaluate("const b = document.getElementById('setupBox'); if(b) b.open = true;")
                tf.locator("#srvUrl").wait_for(state="visible", timeout=10000)
                tf.locator("#srvUrl").fill(SRV_URL)
                tf.locator("#srvKey").fill(SRV_KEY)
                tf.evaluate("if(typeof saveSettings === 'function') saveSettings();")
                tf.evaluate("const b = document.getElementById('setupBox'); if(b) b.open = false;")
                pump_wait(pg, 1000)
                if not tf.evaluate("Boolean(window.__run)"):
                    tf.locator("#runBtn").wait_for(state="visible", timeout=10000)
                    tf.locator("#runBtn").click()
            except Exception as e:
                print(f"⚠️ [Tab {t+1}] Setup/Start માં ભૂલ: {mask_secret(e)}")
                safe_screenshot(pg, f"tab{t+1}-setup-error.png")
                continue

            print(f"▶️ [Tab {t+1}] ચાલુ થઈ ગયું!")
            frames.append((t + 1, tf))
            if t < NUM_TABS - 1:
                pump_wait(pg, 8000)

        if exit_code != 2 and not frames:
            print("❌ એક પણ ટેબ ચાલુ ન થઈ શક્યું!")
            exit_code = 1
        elif frames:
            active_pg = frames[0][1].page
            # 10 મિનિટ સુધી ક્રોસ-ચેક ટેસ્ટ (20 x 30s = 600s)
            for i in range(20):
                pump_wait(active_pg, 30000)
                stop_all = False
                lines = []
                for tab_no, tf in frames:
                    try:
                        st = tf.locator("#stLine").inner_text(timeout=5000)
                        msg = tf.locator("#msgLine").inner_text(timeout=5000)
                        lines.append(f"  [Tab {tab_no}] {st} | {msg}")
                        if "જગ્યા ભરાઈ ગઈ" in msg:
                            stop_all = True
                    except Exception as e:
                        lines.append(f"  [Tab {tab_no}] ભૂલ: {mask_secret(e)}")
                print(f"⏱️ {(i+1)*30}s:\n" + "\n".join(lines))
                if stop_all:
                    print("🛑 સર્વર ફૂલ થઈ ગયું છે, રનર બંધ કરીએ છીએ.")
                    break
    finally:
        target_pg = frames[0][1].page if frames else (pages[-1] if pages else None)
        safe_screenshot(target_pg, "status.png")
        try:
            browser.close()
        except Exception:
            pass

    sys.exit(exit_code)
