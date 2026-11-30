import json, sys
sys.path.insert(0, "bot")
from publish import gql
def T(n):return gql("query($n:String!){__type(name:$n){kind enumValues{name} inputFields{name type{name kind ofType{name kind}}}}}",{"n":n})["__type"]
ci=T("CreatePostInput");print("CREATE",[(f["name"],f["type"]["name"] or f["type"]["ofType"]["name"]) for f in ci["inputFields"]])
for f in ci["inputFields"]:
    t=f["type"]["name"] or f["type"]["ofType"]["name"]
    if t and ("Sched" in t or "Mode" in t or "Metadata" in t):
        x=T(t);print("TYPE",t,[v["name"] for v in x.get("enumValues") or []],[(g["name"],g["type"]["name"] or g["type"]["ofType"]["name"]) for g in x.get("inputFields") or []])
for t in ("TikTokPostMetadataInput","InstagramPostMetadataInput"):
    x=T(t)
    if x:print("TYPE",t,[(g["name"],g["type"]["name"] or g["type"]["ofType"]["name"]) for g in x.get("inputFields") or []])
