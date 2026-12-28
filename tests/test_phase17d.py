import httpx
import pytest
from scripts.check_phase17d import graph_check, tunnel_check, Problem


@pytest.mark.parametrize("ports,ok", [([8018], True), ([8014], False), ([], False),
                                      ([8014,8018], False), ([8018,8018], False)])
def test_tunnels(ports, ok):
    def mock(req):
        assert str(req.url) == "http://127.0.0.1:4040/api/tunnels"
        return httpx.Response(200, json={"tunnels":[
            {"public_url":"https://example.invalid", "config":{"addr":f"http://127.0.0.1:{p}"}}
            for p in ports]})
    with httpx.Client(transport=httpx.MockTransport(mock)) as client:
        if ok:
            assert "8018" in tunnel_check(client)
        else:
            with pytest.raises(Problem):
                tunnel_check(client)


@pytest.fixture
def graph():
    nodes, edges = [], []
    def add(key,kind,**kw):
        nodes.append(dict(id=key,data=dict(title=key+"-test",type=kind,**kw)))
    def link(a,b,port="source"):
        edges.append(dict(source=a,target=b,sourceHandle=port))
    add("start","start")
    add("route","if-else",cases=[dict(case_id=x) for x in "BCDEFG"])
    link("start","route")
    for x in "BCDEFGH":
        parse, reply = "13"+x+"3", "13"+x+"4"
        add(parse,"code")
        add(reply,"answer",answer="{{#"+parse+".answer#}}")
        link("route",parse,x if x!="H" else "false")
        if x == "H":
            add("12D-13H","assigner")
            link(parse,"12D-13H")
            link("12D-13H",reply)
        else:
            link(parse,reply)
    return dict(nodes=nodes,edges=edges)


def test_good_graph(graph):
    assert "通过" in graph_check(graph)


def test_missing_reply(graph):
    graph["edges"].pop()
    with pytest.raises(Problem):
        graph_check(graph)


def test_wrong_answer(graph):
    next(n for n in graph["nodes"] if n["id"]=="13H4")["data"]["answer"]="{{#13G3.answer#}}"
    with pytest.raises(Problem,match="13H"):
        graph_check(graph)


def test_swapped_replies(graph):
    for edge in graph["edges"]:
        if edge["target"] in ("13H4","13G4"):
            edge["target"]="13H4" if edge["target"]=="13G4" else "13G4"
    with pytest.raises(Problem,match="13H"):
        graph_check(graph)

def test_export_alias(graph):
    node = next(n for n in graph["nodes"] if n["id"] == "13B3")
    node["data"].update(type="http-request", error_strategy="fail-branch")
    graph["nodes"].append(dict(id="failure", data=dict(title="failure", type="answer", answer="error")))
    for port, target in [("success-branch","13B4"), ("fail-branch","failure")]:
        graph["edges"].append(dict(source="13B3", target=target, sourceHandle=port))
    graph_check(graph)
    graph["edges"][-2]["target"] = "13C4"
    with pytest.raises(Problem, match="目标不一致"):
        graph_check(graph)


@pytest.mark.parametrize("ref", ["13G3.answer", "13H3.missing", "env.undefined"])
def test_wrong_scope_or_field(graph, ref):
    from scripts.check_phase17d import binding_check
    for n in graph["nodes"]:
        data = n["data"]
        if data["type"] == "code":
            data.update(variables=[], outputs={"answer": {"type":"string"}}, code="def main(): pass")
        elif data["type"] == "start":
            data["variables"] = []
        elif data["type"] == "if-else":
            for case in data["cases"]:
                case["conditions"] = []
    workflow = dict(graph=graph, environment_variables=[], conversation_variables=[])
    assert binding_check(workflow)["templates"] == 7
    next(n for n in graph["nodes"] if n["id"] == "13H4")["data"]["answer"] += "{{#" + ref + "#}}"
    with pytest.raises(Problem, match="上游"):
        binding_check(workflow)
