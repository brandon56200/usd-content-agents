"""Offline, searchable human view of the same catalog the workers retrieve."""
import html
import os
from pathlib import Path
from urllib.parse import quote

def render(store, cards, kit):
    e=lambda v:html.escape(str(v),quote=True)
    def href(path):
        try:
            return quote(Path(os.path.relpath(path,store)).as_posix(),safe="/.")
        except ValueError:
            return path.as_uri()
    def hlink(path,label,download=False):
        attr=' download="'+e(label)+'"' if download else ''
        return f'<a href="{e(href(path))}"{attr}>{e(label)}</a>'
    def bullets(values):
        return ''.join('<li>'+s+'</li>' for s in values)
    stages=[]
    import json
    for g in json.loads((kit/"workflow.json").read_text(encoding="utf8"))["stages"]:
        stages.append((g["id"],g["title"]))
    order={k:i for i,(k,_) in enumerate(stages)}
    rendered=[]
    for c in sorted(cards.values(),key=lambda v:(order.get(v["stages"][0],99),v["title"])):
        sid=c["stages"][0]
        origin=''
        lineage=('<p>Refines <a href="#'+e(c["refines"])+'">'+e(cards.get(c["refines"],{}).get("title",c["refines"]))+'</a>.</p>') if "refines" in c else ""
        if c.get("seed"):
            sources=[e(p) for p in c["evidence"]]
            origin='<h4>Forklift origin</h4><p>'+e(c["case_note"])+'</p><p class="sources">'+' · '.join(sources)+'</p>'
        records=[]
        for r in reversed(c["history"]):
            event=store/"events"/(r["event"]+".json")
            proof=[hlink(store/"proofs"/(p["sha256"]+".bin"),Path(p["path"]).name,True)
                   for p in r["proof"] if (store/"proofs"/(p["sha256"]+".bin")).exists()]
            records.append('<strong>'+e(r["asset"])+' · '+e(r["outcome"])+'</strong> '+e(r["finding"])+
                         (' <em>Earlier approval superseded.</em>' if r["superseded"] else '')+' '+hlink(event,"Review record")+
                         (' · '+' · '.join(proof) if proof else ''))
        hist='<h4>Reviewed uses</h4><ul>'+bullets(records)+'</ul>' if records else ''
        examples=sum(1 for r in c["history"] if r["outcome"]=="counterexample")
        rendered.append(f'''<details class="card" id="{e(c['id'])}" data-stages="{e(' '.join(c['stages']))}" data-status="{e(c['status'])}">
<summary><span class="title">{e(c['title'])}</span><span class="status">{e(c['status'])}</span></summary>
<p class="trigger">{e(c['trigger'])}</p><dl><dt>Try this</dt><dd>{e(c['method'])}</dd>
<dt>Verify it</dt><dd>{e(c['verify'])}</dd><dt>Limits</dt><dd>{e(c['limits'])}</dd></dl>{lineage}{origin}{hist}
<p class="meta">{e(c['id'])} · {e(' / '.join(c['stages']))} · {e(' · '.join(c['tags']))} · {c['specimens']} identified supporting specimen(s) · {examples} counterexample(s)</p></details>''')
    options=''.join(f'<option value="{e(k)}">{e(t)}</option>' for k,t in stages)
    statuses=''.join(f'<option>{e(s)}</option>' for s in sorted({c["status"] for c in cards.values()}))
    guide=hlink(kit/"README.md","Workflow guide")
    policy=hlink(kit/"knowledge/README.md","How evidence accumulates")
    return f'''<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1"><title>Real2Sim technique library</title>
<style>
*{{box-sizing:border-box}}body{{margin:0;background:#f6f5ef;color:#203132;font:16px/1.5 system-ui,sans-serif}}header{{background:#213c3b;color:white;padding:38px max(calc((100vw - 1100px)/2),5vw)}}header h1{{margin:.12em 0;font:clamp(38px,5vw,62px)/1.1 Georgia,serif}}header p{{max-width:760px;color:#dbe9df}}main{{max-width:1140px;margin:auto;padding:20px}}a{{color:#176059;text-underline-offset:3px}}header a{{color:#daeade}}.filters{{display:flex;gap:16px;flex-wrap:wrap;margin:18px 0}}label{{display:grid;gap:4px;font-weight:650;font-size:14px}}label:first-child{{flex:1;min-width:195px}}input,select{{font:inherit;padding:9px;border:1px solid #9cafa5;border-radius:4px;background:#fff}}.card{{background:#fffefa;border:1px solid #d7ded4;border-radius:6px;margin:9px 0;padding:13px 16px;scroll-margin-top:12px}}summary{{cursor:pointer}}.title{{font-weight:660}}.status{{display:inline-block;margin-left:12px;font-size:12px;color:#31564c;background:#e8f0e5;padding:2px 7px;border-radius:4px}}.card[data-status="counterexample recorded"] .status{{color:#793a20;background:#fae8d7}}.trigger{{font:21px/1.35 Georgia,serif}}dl{{display:grid;grid-template-columns:90px 1fr;gap:8px}}dt{{font-weight:650;color:#24554d}}dd{{margin:0}}h4{{margin:14px 0 4px}}p{{margin:.4em 0 .8em}}.meta,.sources,#count{{font-size:13px;color:#4e625b;overflow-wrap:anywhere}}.meta{{border-top:1px solid #dae1d7;padding-top:9px}}[hidden]{{display:none!important}}@media(max-width:600px){{main{{padding:12px}}dl{{display:block}}dd{{margin-bottom:10px}}.filters{{display:grid}}.status{{margin:4px 0 0 5px}}}}
</style></head><body><header><a href="{e(href(kit/'README.md'))}">Real2Sim field guide</a><h1>Technique library</h1><p>Find a diagnostic by symptom, stage or material. Each entry gives a procedure, a way to falsify the result, and the evidence behind it.</p></header><main>
<p>{guide} · {policy}</p><form class="filters" onsubmit="return false"><label>Find a technique<input id="search" type="search" placeholder="Try scuff, jaw, socket, or light"></label><label>Stage<select id="stage"><option value="">All stages</option>{options}</select></label><label>Evidence<select id="status"><option value="">All evidence</option>{statuses}</select></label></form>
<p id="count" aria-live="polite"></p><section>{''.join(rendered)}</section></main><script>
const cards=Array.from(document.querySelectorAll('.card')), search=document.getElementById('search'),stage=document.getElementById('stage'),statusFilter=document.getElementById('status');
function update(){{const terms=search.value.toLowerCase().trim().split(/\\s+/).filter(Boolean);let n=0;for(const c of cards){{const text=c.textContent.toLowerCase();const ok=terms.every(t=>text.includes(t))&&(!stage.value||c.dataset.stages.split(' ').includes(stage.value))&&(!statusFilter.value||c.dataset.status===statusFilter.value);c.hidden=!ok;if(ok)n++;}}document.getElementById('count').textContent=n+' of '+cards.length+' techniques';}}
for(const el of [search,stage,statusFilter])el.addEventListener('input',update);
const query=new URLSearchParams(location.search);stage.value=query.get('stage')||'';search.value=query.get('q')||'';update();const target=document.getElementById(location.hash.slice(1));if(target && target.classList.contains('card'))target.open=true;
</script></body></html>'''
