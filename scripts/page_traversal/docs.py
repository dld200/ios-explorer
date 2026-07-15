"""页面列表和页面拓扑文档生成。功能说明由 AI 另行输出。"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict, List


def generate_docs(store) -> List[str]:
    store.docs_dir.mkdir(parents=True, exist_ok=True)
    pages = [
        {
            **page,
            "control_relations": [
                relation for relation in store.control_relations if relation["page_id"] == page["page_id"]
            ],
        }
        for page in store.pages.values()
    ]
    topology = {
        "app": store.state.get("bundle_id", ""),
        "root_page_id": store.state.get("root_page_id"),
        "pages": pages,
        "edges": store.edges,
    }
    outputs = {
        "pages.json": json.dumps(pages, ensure_ascii=False, indent=2),
        "pages.md": _pages_md(pages),
        "topology.json": json.dumps(topology, ensure_ascii=False, indent=2),
        "topology.html": _topology_html(topology),
        "topology.md": _topology_md(pages, store.edges),
        "control_relations.json": json.dumps(store.control_relations, ensure_ascii=False, indent=2),
        "functions_input.json": json.dumps(
            {
                "instruction": "根据页面、拓扑和真实动作历史撰写 functions.md；不要声称未验证的功能已成功。",
                "pages": pages,
                "edges": store.edges,
                "history": store.history,
                "decisions": store.decisions,
                "stop_reason": store.state.get("stop_reason"),
            },
            ensure_ascii=False,
            indent=2,
        ),
    }
    paths = []
    for filename, content in outputs.items():
        path = store.docs_dir / filename
        path.write_text(content, encoding="utf-8")
        paths.append(str(path))
    return paths


def _topology_html(topology: Dict[str, Any]) -> str:
    """生成不依赖外部 CDN 的可视化拓扑 HTML。"""
    data = json.dumps(topology, ensure_ascii=False).replace("<", "\\u003c")
    return """<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>iOS 页面拓扑</title><style>
body{margin:0;padding:24px;background:#f5f7fb;color:#172033;font:14px -apple-system,BlinkMacSystemFont,"Segoe UI",sans-serif}
h1{margin:0 0 6px}.meta{color:#56657d;margin-bottom:18px}.panel{background:#fff;border-radius:12px;padding:16px;margin-bottom:20px;box-shadow:0 2px 12px #17203318;overflow:auto}
.topology-panel{overflow:visible;background:transparent;box-shadow:none}.topology-layout{display:flex;align-items:flex-start;gap:24px;width:100%}.topology-layout>#graph{order:1;flex:1 1 auto;min-width:0}.preview-panel{order:2;flex:0 0 320px;min-height:320px;border-left:1px solid #e6eaf0;padding:0 0 0 24px;margin:0;overflow:visible}.preview-panel h2{margin:0 0 16px;white-space:normal;overflow-wrap:anywhere;line-height:1.35}.preview{display:block;margin:0;padding:0}.preview img{display:block;width:100%;max-width:100%;max-height:520px;object-fit:contain;object-position:top center;margin:0 0 16px}.preview h3,.preview div{overflow-wrap:anywhere;word-break:break-word;white-space:normal}.preview h3{line-height:1.35;margin:0 0 8px}.preview p{overflow-wrap:anywhere}
#graph{min-width:0;width:auto;height:760px;background:transparent}svg{display:block;width:100%;height:100%}.edge,.edge-label{pointer-events:none;opacity:0}.edge{fill:none;stroke:#aab5c5;stroke-width:1.5;stroke-linecap:round;stroke-linejoin:round;marker-end:url(#arrow);transition:opacity .15s,stroke .15s}.edge-label{fill:#66758c;font-size:11px;font-weight:600;text-anchor:middle;paint-order:stroke;stroke:#f5f7fb;stroke-width:6;stroke-linejoin:round;transition:opacity .15s,fill .15s}.edge.dim,.edge-label.dim{opacity:0}.edge.active,.edge-label.active{opacity:1}.edge.active{stroke:#e04f3f;stroke-width:1.5;marker-end:url(#arrowActive)}.edge-label.active{fill:#c53427;font-size:11px;stroke-width:6}
.node{cursor:pointer}.node image{cursor:pointer;opacity:.95}.node.selected image{opacity:1;filter:drop-shadow(0 0 5px #e04f3f)}.node text{fill:#172033;font-size:13px;text-anchor:middle}.node .caption{font-weight:700}.node.selected .caption{fill:#c53427}.preview{display:block;width:100%}.preview img{display:block;width:100%;max-width:100%;max-height:500px;object-fit:contain;background:transparent;margin:0 0 16px}.preview>div{display:block;width:100%;overflow-wrap:anywhere;word-break:break-word}.preview .empty{color:#66758c;padding:10px 0}
table{width:100%;border-collapse:collapse}th,td{padding:10px 8px;border-bottom:1px solid #e6eaf0;text-align:left;vertical-align:top}th{color:#56657d;font-size:12px}code{background:#eef1f6;padding:2px 5px;border-radius:4px}
</style></head><body><h1 id="title"></h1><div class="meta" id="meta"></div><section class="panel topology-panel"><div class="topology-layout"><div id="graph"></div><aside class="preview-panel"><div id="preview" class="preview"><div class="empty">点击截图查看并高亮路径。</div></div></aside></div></section><section class="panel"><h2>页面列表</h2><table><thead><tr><th>ID</th><th>名称</th><th>说明</th><th>访问次数</th></tr></thead><tbody id="pages"></tbody></table></section>
<script>const data=__TOPOLOGY_DATA__, esc=s=>String(s??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const ps=data.pages||[],es=data.edges||[],w=Math.max(900,Math.ceil(Math.sqrt(ps.length||1))*235+50),h=Math.max(600,Math.ceil(Math.sqrt(ps.length||1))*150+40),rootId=data.root_page_id,others=ps.filter(p=>p.page_id!==rootId),pos={},byId=Object.fromEntries(ps.map(p=>[p.page_id,p]));
const cy=h*.42;if(rootId)pos[rootId]={x:w/2,y:cy};const rx=Math.min(390,w*.38),ry=Math.min(250,h*.36);others.forEach((p,i)=>{const angle=-Math.PI/2+i*2*Math.PI/Math.max(others.length,1);pos[p.page_id]={x:w/2+rx*Math.cos(angle),y:cy+ry*Math.sin(angle)}});
document.title=(data.app||'App')+' · 页面拓扑';document.getElementById('title').textContent=document.title;document.getElementById('meta').textContent=`${ps.length} 个页面 · ${es.length} 条连接 · 根页面：${data.root_page_id||'无'}`;
const shot=p=>p.representative_screenshot?('../'+p.representative_screenshot):'';
const curve=(a,b)=>{let dx=b.x-a.x,dy=b.y-a.y,cx=(a.x+b.x)/2-dy*.16,cy=(a.y+b.y)/2+dx*.16;return {d:`M ${a.x} ${a.y} Q ${cx} ${cy} ${b.x} ${b.y}`,x:cx,y:cy}};
const lines=es.map((e,i)=>{let a=pos[e.from_page_id],b=pos[e.to_page_id];if(!a||!b)return '';let c=curve(a,b),l=(e.actions||[]).map(x=>x.locator||x.type).join(', ');return `<path class="edge" data-from="${esc(e.from_page_id)}" data-to="${esc(e.to_page_id)}" d="${c.d}"/><text class="edge-label" data-from="${esc(e.from_page_id)}" data-to="${esc(e.to_page_id)}" x="${c.x}" y="${c.y-7}">${esc(l)}</text>`}).join('');
const nodes=ps.map(p=>{let q=pos[p.page_id],img=shot(p);return `<g class="node" data-id="${esc(p.page_id)}">${img?`<image href="${esc(img)}" x="${q.x-58}" y="${q.y-52}" width="116" height="132" preserveAspectRatio="xMidYMid meet"/>`:''}<text class="caption" x="${q.x}" y="${q.y+94}">${esc(p.page_name||p.page_id)}</text><text x="${q.x}" y="${q.y+111}" font-size="10">${esc(p.page_id)}</text></g>`}).join('');
document.getElementById('graph').innerHTML=`<svg viewBox="0 0 ${w} ${h}"><defs><marker id="arrow" markerWidth="6" markerHeight="6" refX="5" refY="3" orient="auto"><path d="M0,0 L0,6 L5,3 z" fill="#aab5c5"/></marker><marker id="arrowActive" markerWidth="7" markerHeight="7" refX="6" refY="3" orient="auto"><path d="M0,0 L0,6 L6,3 z" fill="#e04f3f"/></marker></defs>${nodes}${lines}</svg>`;
function selectPage(id){document.querySelectorAll('.node').forEach(n=>n.classList.toggle('selected',n.dataset.id===id));document.querySelectorAll('.edge,.edge-label').forEach(e=>{let on=e.dataset.from===id||e.dataset.to===id;e.classList.toggle('active',on);e.classList.toggle('dim',!on)});let p=byId[id],u=shot(p);document.getElementById('preview').innerHTML=u?`<img src="${esc(u)}" alt="${esc(p.page_name)}"><div><h3>${esc(p.page_name)}</h3><div>${esc(p.description||'')}</div><p><code>${esc(p.page_id)}</code></p></div>`:`<div class="empty">该页面没有截图：${esc(p.page_name)}</div>`;}
document.querySelectorAll('.node').forEach(n=>n.addEventListener('click',()=>selectPage(n.dataset.id)));
if(rootId)selectPage(rootId);
document.getElementById('pages').innerHTML=ps.map(p=>`<tr><td><code>${esc(p.page_id)}</code></td><td>${esc(p.page_name)}</td><td>${esc(p.description)}</td><td>${esc(p.visits??'')}</td></tr>`).join('');</script></body></html>
""".replace("__TOPOLOGY_DATA__", data)


def _pages_md(pages: List[Dict[str, Any]]) -> str:
    lines = ["# 页面列表", "", "| ID | 页面名 | 描述 | 访问次数 |", "| --- | --- | --- | ---: |"]
    for page in pages:
        lines.append(
            "| %s | %s | %s | %s |"
            % (page["page_id"], page["page_name"], _cell(page.get("description", "")), page.get("visits", 0))
        )
    if not pages:
        lines.append("| - | - | 本次遍历没有登记页面 | 0 |")
    lines.extend(["", "## 页内控件关系", ""])
    relations_found = False
    for page in pages:
        relations = page.get("control_relations") or []
        if not relations:
            continue
        relations_found = True
        lines.append("### %s" % page["page_name"])
        for relation in relations:
            trigger = relation.get("trigger") or {}
            source = "%s `%s`" % (trigger.get("type", ""), trigger.get("locator", ""))
            reveals = ", ".join("`%s`" % item.get("locator", "") for item in relation.get("reveals") or [])
            lines.append("- %s → 显示 %s" % (source, reveals))
        lines.append("")
    if not relations_found:
        lines.append("（未记录页内控件显示关系）")
    return "\n".join(lines) + "\n"


def _topology_md(pages: List[Dict[str, Any]], edges: List[Dict[str, Any]]) -> str:
    names = {page["page_id"]: page["page_name"] for page in pages}
    lines = ["# 页面拓扑", "", "```mermaid", "graph TD"]
    for page in pages:
        lines.append('    %s["%s"]' % (page["page_id"], page["page_name"].replace('"', "'")))
    for edge in edges:
        label = _actions_label(edge.get("actions", []))
        lines.append(
            '    %s -->|"%s"| %s'
            % (edge["from_page_id"], label.replace('"', "'"), edge["to_page_id"])
        )
    lines.extend(["```", "", "## 跳转记录", ""])
    if not edges:
        lines.append("（尚未记录跨页面跳转）")
    for edge in edges:
        lines.append(
            "- `%s` -- %s --> `%s`"
            % (
                names.get(edge["from_page_id"], edge["from_page_id"]),
                _actions_label(edge.get("actions", [])),
                names.get(edge["to_page_id"], edge["to_page_id"]),
            )
        )
    return "\n".join(lines) + "\n"


def _cell(value: str) -> str:
    return str(value).replace("|", "\\|").replace("\n", " ")


def _actions_label(actions: List[Dict[str, Any]]) -> str:
    return " → ".join("%s `%s`" % (item.get("type", ""), item.get("locator", "")) for item in actions)
