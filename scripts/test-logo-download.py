import requests
urls = {
    "hltv_legacy_500": "https://img-cdn.hltv.org/teamlogo/RWbHH6RA8uGwJurGeLFvSr.png?ixlib=java-2.1.0&s=d6719333a3aceca85be0a2bc9196a46c&w=500",
    "liquipedia_furia": "https://liquipedia.net/commons/images/a/aa/FURIA_Esports_allmode.png",
    "official_legacy_site": "https://cdn.prod.website-files.com/69657d2f4b1a4f914e5246e8/6afc3892efce1a7df954efb8_6af5d07115601a1dcbda59bd_6af5cfaf87048c10a818d1bb_hero.jpeg",
}
s=requests.Session()
s.headers.update({"User-Agent":"Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/131.0 Safari/537.36","Referer":"https://www.hltv.org/"})
for name,url in urls.items():
    try:
        r=s.get(url,timeout=30)
        print(name, r.status_code, r.headers.get("content-type"), len(r.content), r.url)
        print("magic",r.content[:20])
    except Exception as e:
        print(name,"ERROR",repr(e))
