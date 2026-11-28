"""Keep localmoversbc.ca's page cache warm and catch broken styling.

Runs on Roham's Mac every 2 hours (launchd: com.rgmarketing.localmovers-warm).
GitHub's IPs get a bot challenge from the host, so it cannot run in Actions. For every URL in the site's sitemaps it loads the page
like a visitor (so SpeedyCache stores it), then checks:
  - the page answers 200 and ends up cached
  - every Elementor stylesheet the cached page links to still exists
If a stylesheet is missing it requests the page with ?cb=<time>, which makes
Elementor write the file again (self-heal), and checks again.
Silent when everything is fine. For what it could not fix it triggers the
"Local Movers site alert" workflow in this repo, which sends the Telegram
message with the client reminders bot. Stdlib only.
"""
import json, os, re, sys, time, urllib.request, urllib.error

SITE = "https://localmoversbc.ca"
UA = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36 LocalMoversCacheWarm"
GAP = 1.5  # seconds between page requests, the host graylists bursts

def get(url, timeout=60, method="GET"):
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept-Encoding": "identity"}, method=method)
    t = time.time()
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            body = r.read().decode("utf-8", "replace") if method == "GET" else ""
            return r.status, body, time.time() - t
    except urllib.error.HTTPError as e:
        return e.code, "", time.time() - t
    except Exception as e:
        return 0, str(e), time.time() - t

def sitemap_urls():
    st, idx, _ = get(SITE + "/sitemap_index.xml")
    if st != 200 or "<sitemapindex" not in idx:
        print("sitemap_index:", st, len(idx), repr(idx[:160]))
    maps = re.findall(r"<loc>([^<]+)</loc>", idx) if st == 200 else []
    urls = []
    for m in maps:
        st, x, _ = get(m)
        urls += re.findall(r"<loc>([^<]+)</loc>", x)
        time.sleep(GAP)
    urls = [u for u in dict.fromkeys(urls) if u.startswith(SITE) and not re.search(r"\.(jpe?g|png|webp|gif|svg|pdf)$", u)]
    if SITE + "/" not in urls:
        urls.insert(0, SITE + "/")
    return urls

def cached(body):
    return "Cache by SpeedyCache" in body[-300:]

def css_links(body):
    return set(re.findall(r'(https://localmoversbc\.ca/wp-content/uploads/elementor/css/[^"\'?\s]+\.css)', body))

def telegram(text):
    if os.environ.get("NOTIFY", "1") != "1":
        print("NOTIFY off (test run); message would be:\n" + text)
        return
    import subprocess
    gh = os.environ.get("GH_BIN", "/opt/homebrew/bin/gh")
    try:
        r = subprocess.run([gh, "workflow", "run", "localmovers-alert.yml", "-R", "rohamghiasicw-star/client-reminders", "-f", "text=" + text[:3900]], capture_output=True, text=True, timeout=60)
        print("alert relay:", r.returncode, r.stderr[:200])
    except Exception as e:
        print("alert relay failed:", e)
    try:
        subprocess.run(["osascript", "-e", 'display notification "Local Movers site check found a problem. See Telegram." with title "Local Movers"'], timeout=10)
    except Exception:
        pass

def main():
    urls = sitemap_urls()
    if len(urls) < 50:
        telegram(f"Local Movers cache warmer: the sitemap only gave {len(urls)} URLs (expected about 111). Check https://localmoversbc.ca/sitemap_index.xml")
        sys.exit(1)
    built, bad, slow = [], [], []
    page_css = {}
    for u in urls:
        st, body, dt = get(u)
        if st != 200:
            time.sleep(GAP); st, body, dt = get(u)
        if st != 200:
            bad.append(f"{u} answered {st or body[:80]}")
        else:
            if not cached(body):
                built.append(u)
            page_css[u] = css_links(body)
            if dt > 3:
                slow.append(f"{u} {dt:.1f}s")
        time.sleep(GAP)
    # second pass: pages that were built just now must be cached now
    not_cached = []
    for u in built:
        st, body, dt = get(u)
        if st == 200 and not cached(body):
            not_cached.append(u)
        if st == 200:
            page_css[u] = css_links(body)
        time.sleep(GAP)
    # stylesheet check with self-heal
    all_css = {c for s in page_css.values() for c in s}
    missing = []
    for c in sorted(all_css):
        st, _, _ = get(c, method="HEAD")
        if st != 200:
            missing.append(c)
        time.sleep(0.3)
    healed, still = [], []
    for c in missing:
        users = [u for u, s in page_css.items() if c in s]
        for u in users[:1]:
            get(u + ("&" if "?" in u else "?") + "cb=" + str(int(time.time())))
            time.sleep(GAP)
        st, _, _ = get(c, method="HEAD")
        (healed if st == 200 else still).append(f"{c.rsplit('/',1)[-1]} (used by {len(users)} pages, e.g. {users[0] if users else '?'})")
    print(f"{len(urls)} URLs, {len(built)} were cold and got built, {len(not_cached)} still not cached, {len(bad)} errors, {len(all_css)} stylesheets, {len(missing)} missing, {len(healed)} healed")
    for line in slow[:20]:
        print("slow:", line)
    problems = []
    if bad: problems.append("Pages not answering:\n" + "\n".join(bad[:15]))
    if still: problems.append("Styling files missing and NOT fixed by a fresh render (pages may look unstyled):\n" + "\n".join(still[:15]))
    if len(not_cached) > 5: problems.append(f"{len(not_cached)} pages would not cache (cache may be off):\n" + "\n".join(not_cached[:10]))
    if healed: print("Healed:", healed)
    if problems:
        telegram("Local Movers site check (cache warmer)\n\n" + "\n\n".join(problems) + "\n\nTried: reload + fresh render. Still broken above.")
        sys.exit(1)

if __name__ == "__main__":
    main()
