"""Check relative documentation links and the public Dify graph without executing nodes."""
from pathlib import Path
from graphlib import TopologicalSorter
from html import escape
import argparse
import hashlib
import re
import yaml

ROOT = Path(__file__).resolve().parents[1]


def diagram():
    flow = yaml.safe_load((ROOT/'dify/store_agent.yml').read_text('utf8'))['workflow']
    assert {e['name']:e['value'] for e in flow['environment_variables']} == {
        'API_BASE_URL':'', 'API_TOKEN':''}
    graph = flow['graph']
    nodes = {n['id']:n for n in graph['nodes']}
    assert len(nodes) == len(graph['nodes']) == 96
    deps = {key:set() for key in nodes}
    elements = ['<svg xmlns="http://www.w3.org/2000/svg" width="4600" height="5880" viewBox="-60 -1420 4600 5880">',
                '<rect x="-60" y="-1420" width="4600" height="5880" fill="#f5f9fa"/>',
                '<text x="0" y="-1310" font-size="44" fill="#144053">StoreOps / Dify · 96 节点 · 95 条连接</text>']
    assert len(graph['edges']) == 95
    for edge in graph['edges']:
        a,b = edge['source'],edge['target']
        deps[b].add(a)
        left,right = nodes[a]['position'],nodes[b]['position']
        x,y = left['x']+270,left['y']+35
        u,v = right['x'],right['y']+35
        elements.append(f'<path d="M{x} {y} C{x+44} {y} {u-44} {v} {u} {v}" stroke="#82aaba" fill="none" stroke-width="3"/>')
    assert sum(not p for p in deps.values()) == 1
    list(TopologicalSorter(deps).static_order())
    for n in nodes.values():
        data = n['data']
        if data['type']=='http-request':
            assert data['url'].startswith('{{#env.API_BASE_URL#}}/')
        if data['type']=='code' and data.get('code_language')=='python3':
            compile(data['code'],data['title'],'exec')
        x,y = n['position']['x'],n['position']['y']
        color = '#08695e' if data['type'] in ('llm','http-request') else '#21415e'
        elements.append(f'<g transform="translate({x},{y})"><rect width="270" height="70" rx="10" fill="{color}"/>'
                        f'<text x="12" y="26" font-size="14" fill="#adede6">{escape(data["type"])}</text>'
                        f'<text x="12" y="53" font-size="16" fill="white">{escape(data["title"])}</text></g>')
    return '\n'.join(elements+['</svg>'])+'\n'


def check_licenses():
    # Compare text after line-ending normalization for Windows checkouts.
    files = {
        "LICENSE": "b4856894b9f55761ef5fc6cb1d05f95188f936403743f506bf25d1255f8db2bb",
        "static/vendor/echarts.min.js": "e84270bd0cd5bdf60fefc26d00c2a391cb2e81f4d26a7a9ee16185a54773a3cf",
        "static/vendor/echarts.LICENSE.txt": "634293835b43a6dd2094fa39182a3d9a6b9ca43b7fdb9ac354e8037af2a3093a",
        "static/vendor/echarts.NOTICE.txt": "fa99ac3af859d0e13166906dc53a73ad34a08898da7e8ae83407275496e9e30c",
        "static/vendor/echarts.LICENSE-d3.txt": "e1211892da0b0e0585b7aebe8f98c1274fba15bafe47fa1f4ee8a7a502c06304",
    }
    for name, expected in files.items():
        data = (ROOT/name).read_bytes().replace(b'\r\n', b'\n')
        if hashlib.sha256(data).hexdigest() != expected:
            raise SystemExit(f"Review changed license or vendored asset: {name}")


def check(write=False):
    check_licenses()
    dest=ROOT/'docs/dify.svg'
    svg=diagram()
    if write:
        dest.write_text(svg,encoding='utf8')
    assert dest.read_text('utf8') == svg, 'Regenerate diagram with --diagram'
    paths = [ROOT/n for n in ('README.md','SYNC.md','CHANGELOG.md','CONTRIBUTING.md','SECURITY.md','THIRD_PARTY_NOTICES.md')]
    for sub in ('docs','dify','.github'):
        paths.extend((ROOT/sub).rglob('*.md'))
    errors=[]
    for path in paths:
        for link in re.findall(r'\]\(([^)\n]+)\)',path.read_text('utf-8-sig')):
            if link.startswith(('https://','http://','#','mailto:')):
                continue
            target=(path.parent/link.split('#')[0]).resolve()
            if not target.is_relative_to(ROOT) or not target.exists():
                errors.append(f'{path.name}: {link}')
    if errors:
        raise SystemExit('\n'.join(errors))
    print(f'{len(paths)} documents checked, Dify graph OK')


if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('--diagram',action='store_true')
    check(parser.parse_args().diagram)
