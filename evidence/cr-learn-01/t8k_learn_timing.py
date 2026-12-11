"""CR-LEARN-01 B-2: graq_learn latency on an 8k-node graph backed by scratch Neo4j CE.

Usage: GRAQLE_TEST_NEO4J_CE_URI=bolt://localhost:7690 NEO4J_PASSWORD=... python t8k_learn_timing.py
Refuses the shared 7687. Seeds 8,000 CogniNode rows (id prefix t8k-), times 5 entity and 5 knowledge
learns through KogniDevServer with write-through to Neo4j, prints JSON, then deletes everything it created.
"""
import asyncio, json, os, statistics, sys, time
from urllib.parse import urlparse
from graqle.connectors.neo4j import Neo4jConnector
from graqle.core.edge import CogniEdge
from graqle.core.graph import Graqle
from graqle.core.node import CogniNode
from graqle.plugins.mcp_dev_server import KogniDevServer

URI = os.environ.get("GRAQLE_TEST_NEO4J_CE_URI", "")
if not URI or urlparse(URI).port in (None, 7687):
    sys.exit("refusing: scratch URI required (never 7687)")
N = 8000
c = Neo4jConnector(uri=URI, username="neo4j", password=os.environ["NEO4J_PASSWORD"])
drv = c._get_driver()

KIDS = []  # knowledge node ids returned by graq_learn (knowledge_<sha256>), cleaned up with the t8k- seeds

def cleanup():
    with drv.session(database=c._database) as s:
        s.run("MATCH (n:CogniNode) WHERE n.id STARTS WITH $p DETACH DELETE n", p="t8k-").consume()
        s.run("MATCH (n:CogniNode) WHERE n.id IN $ids DETACH DELETE n", ids=list(KIDS)).consume()

cleanup()
ids = ["t8k-%05d" % i for i in range(N)]
t0 = time.perf_counter()
c.save({i: {"label": i, "entity_type": "Module", "description": "seed %s" % i} for i in ids},
       {"t8k-e%05d" % k: {"source": ids[k], "target": ids[k + 1], "relationship": "IMPORTS"} for k in range(N - 1)})
seed_s = time.perf_counter() - t0
nodes = {i: CogniNode(id=i, label=i, entity_type="Module", description="seed %s" % i) for i in ids}
edges = {"t8k-e%05d" % k: CogniEdge(id="t8k-e%05d" % k, source_id=ids[k], target_id=ids[k + 1],
                                    relationship="IMPORTS", weight=1.0) for k in range(N - 1)}
g = Graqle(nodes=nodes, edges=edges)
g._neo4j_connector = c
s = KogniDevServer.__new__(KogniDevServer)
s._graph_file = "neo4j://" + URI
s._graph = g
s._kg_load_state = "LOADED"
s._load_graph = lambda: g
res = {"head": os.environ.get("HEAD", "?"), "graph_nodes": N, "seed_seconds": round(seed_s, 3), "entity": [], "knowledge": []}
try:
    for k in range(5):
        t = time.perf_counter()
        r = json.loads(asyncio.run(s._handle_learn_entity({"entity_id": "t8k-learn-ent-%d" % k, "description": "timing entity %d" % k})))
        res["entity"].append({"seconds": round(time.perf_counter() - t, 4), "recorded": r.get("recorded"), "persistence": r.get("persistence")})
        t = time.perf_counter()
        r = json.loads(asyncio.run(s._handle_learn_knowledge({"description": "t8k timing fact %d about module t8k-%05d" % (k, k), "domain": "t8k"})))
        res["knowledge"].append({"seconds": round(time.perf_counter() - t, 4), "recorded": r.get("recorded"), "persistence": r.get("persistence"), "node_id": r.get("node_id")})
        if r.get("node_id"):
            KIDS.append(r["node_id"])
    for m in ("entity", "knowledge"):
        xs = [x["seconds"] for x in res[m]]
        res[m + "_median_s"] = round(statistics.median(xs), 4)
        res[m + "_max_s"] = round(max(xs), 4)
    with drv.session(database=c._database) as q:
        res["t8k_nodes_in_neo4j_before_cleanup"] = q.run("MATCH (n:CogniNode) WHERE n.id STARTS WITH $p RETURN count(n) AS c", p="t8k-").single()["c"]
        res["knowledge_ids_returned"] = len(KIDS)
        res["knowledge_nodes_in_neo4j_before_cleanup"] = q.run("MATCH (n:CogniNode) WHERE n.id IN $ids RETURN count(n) AS c", ids=list(KIDS)).single()["c"]
finally:
    cleanup()
    with drv.session(database=c._database) as q:
        res["t8k_nodes_after_cleanup"] = q.run("MATCH (n:CogniNode) WHERE n.id STARTS WITH $p RETURN count(n) AS c", p="t8k-").single()["c"]
        res["knowledge_nodes_after_cleanup"] = q.run("MATCH (n:CogniNode) WHERE n.id IN $ids RETURN count(n) AS c", ids=list(KIDS)).single()["c"]
        res["leftover_t8k_domain_knowledge"] = q.run("MATCH (n:CogniNode) WHERE n.id STARTS WITH 'knowledge_' AND n.description STARTS WITH $d RETURN count(n) AS c", d="t8k timing fact").single()["c"]
print(json.dumps(res, indent=1))
