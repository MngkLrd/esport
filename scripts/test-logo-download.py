import requests
base = "https://img-cdn.hltv.org/teamlogo/RWbHH6RA8uGwJurGeLFvSr.png"
urls = {
    "signed_500": base + "?ixlib=java-2.1.0&s=d6719333a3aceca85be0a2bc9196a46c&w=500",
    "no_signature_500": base + "?ixlib=java-2.1.0&w=500",
    "old_signature_500": base + "?ixlib=java-2.1.0&s=3d251032e156cab2f6df8c630ca29745&w=500",
    "old_signature_100": base + "?ixlib=java-2.1.0&s=3d251032e156cab2f6df8c630ca29745&w=100",
    "no_query": base,
}
s=requests.Session()
s.headers.update({"User-Agent":"Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/131.0 Safari/537.36","Referer":"https://www.hltv.org/"})
for name,url in urls.items():
    try:
        r=s.get(url,timeout=30)
        print(name, r.status_code, r.headers.get("content-type"), len(r.content), r.headers.get("content-length"), r.url)
        print("magic",r.content[:20])
    except Exception as e:
        print(name,"ERROR",repr(e))
