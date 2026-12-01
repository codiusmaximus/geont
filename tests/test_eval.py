"""Prompt wording and scoring. No network calls."""

import json

from src.eval.prompt import render_prompt
from src.eval.report import summarize
from src.eval.score import score_task
from src.ontology.render import parse_facts
from src.settings import ROOT


def _task(name: str) -> dict:
    path = ROOT / "tasks" / "real" / f"{name}.json"
    return json.loads(path.read_text(encoding="utf-8"))


def _entities() -> dict:
    return json.loads((ROOT / "tasks" / "entities.json").read_text(encoding="utf-8"))


def test_v0_has_no_ontology_and_v2_has_the_rules():
    task = _task("spatial_inference__d2_x0_log__0000")
    entities = _entities()
    v0 = render_prompt(task, "v0", "en", entities)
    v2 = render_prompt(task, "v2", "en", entities)
    assert "and an ontology" not in v0.split("Facts:")[0]
    assert "transitive" not in v0
    assert "and an ontology" in v2
    assert "`within` is transitive." in v2
    assert "Supermarket, ConvenienceStore" in v2.split("Facts:", 1)[0]
    assert "Same types and relations as v1" not in v2
    assert v0.split("Facts:", 1)[1] == v2.split("Facts:", 1)[1]
    place, _relation, borough = task["facts"][0]
    assert f"{entities[place]['name']} is within {entities[borough]['name']}." in v0
    assert entities[task["answer"]]["name"] in v0


def test_scores_names_bools_and_abstention():
    entities = _entities()
    spatial = _task("spatial_inference__d2_x0_log__0000")
    gold_name = entities[spatial["answer"]]["name"]
    named = score_task(spatial, json.dumps({"answer": gold_name}), entities)
    assert named["exact"] == 1
    other = next(record["name"] for key, record in entities.items() if key != spatial["answer"] and record["kind"] == "region")
    wrong = score_task(spatial, json.dumps({"answer": other}), entities)
    assert wrong["exact"] == 0
    category = _task("category_inference__dx_x0_log__0000")
    assert score_task(category, json.dumps({"answer": category["answer"]}), entities)["exact"] == 1
    assert score_task(category, json.dumps({"answer": not category["answer"]}), entities)["exact"] == 0
    missing = _task("not_determinable__d2_x0_log__0000")
    assert score_task(missing, '{"answer": "CANNOT_DETERMINE"}', entities)["exact"] == 1
    assert score_task(missing, "not json", entities)["parsed"] is False
    combined = _task("combined_filter__d2_x0_log__0000")
    names = [entities[item]["name"] for item in combined["answer"]]
    scored = score_task(combined, json.dumps({"answer": names}), entities)
    assert scored["exact"] == 1
    assert scored["f1"] == 1


def test_summary_counts_exact_by_version():
    rows = [
        {"run_id": "20261127T153611Z-gpt-4o-mini", "task_id": "a", "type": "spatial_inference", "preset": "easy", "version": "v0", "format": "en", "model": "gpt-4o-mini", "temperature": 0, "question": "Where?", "gold": "UKI53", "predicted": "CANNOT_DETERMINE", "exact": 0, "input_tokens": 10, "output_tokens": 2},
        {"run_id": "20261127T153611Z-gpt-4o-mini", "task_id": "a", "type": "spatial_inference", "preset": "easy", "version": "v1", "format": "en", "model": "gpt-4o-mini", "temperature": 0, "question": "Where?", "gold": "UKI53", "predicted": "Redbridge and Waltham Forest", "exact": 1, "input_tokens": 20, "output_tokens": 4},
    ]
    summary = summarize(rows, {"UKI53": {"name": "Redbridge and Waltham Forest", "anon": "U019"}})
    assert summary["when"] == "27 Nov 2026"
    assert summary["by_version"][0]["exact"] == 0
    assert summary["by_version"][1]["accuracy"] == 1
    assert summary["tasks"][0]["gold"] == "Redbridge and Waltham Forest"
    assert summary["tokens"] == 36


def test_facts_stay_sentences_and_spo_is_the_ontology():
    task = _task("combined_filter__d2_x0_log__0000")
    entities = _entities()
    expected = [tuple(fact) for fact in task["facts"]]
    english = render_prompt(task, "v2", "en", entities)
    facts = english.split("Facts:", 1)[1]
    for fmt in ("en", "json", "ttl"):
        prompt = render_prompt(task, "v2", fmt, entities)
        assert prompt.split("Facts:", 1)[1] == facts
        assert parse_facts(prompt, fmt, entities, task) == expected
        assert '"s":' not in prompt.split("Facts:", 1)[1]
    v0 = render_prompt(task, "v0", "json", entities)
    assert '"s":' not in v0
    v1 = render_prompt(task, "v1", "json", entities).split("Facts:", 1)[0]
    v2 = render_prompt(task, "v2", "json", entities).split("Facts:", 1)[0]
    assert '"s": "Supermarket"' in v1
    assert "TransitiveProperty" not in v1
    assert '"s": "within"' in v2 and "TransitiveProperty" in v2
    assert "owl:TransitiveProperty" in render_prompt(task, "v2", "ttl", entities).split("Facts:", 1)[0]


def test_gpt5_payload_has_reasoning_effort_and_no_temperature(monkeypatch):
    import io

    from src.eval import run

    sent = []

    class _Response(io.BytesIO):
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

    def fake_urlopen(request, timeout):
        sent.append(json.loads(request.data))
        body = {"choices": [{"message": {"content": "{}"}}], "usage": {"prompt_tokens": 1, "completion_tokens": 2, "completion_tokens_details": {"reasoning_tokens": 1}}}
        return _Response(json.dumps(body).encode())

    monkeypatch.setattr(run, "_api_key", lambda: "test")
    monkeypatch.setattr(run.urllib.request, "urlopen", fake_urlopen)
    result = run.complete("gpt-5.2", "hi", 0.7, "medium")
    assert "temperature" not in sent[-1] and sent[-1]["reasoning_effort"] == "medium"
    assert result["reasoning_tokens"] == 1
    run.complete("gpt-4o-mini", "hi", 0.7, "medium")
    assert sent[-1]["temperature"] == 0.7 and "reasoning_effort" not in sent[-1]


def test_aggregate_keeps_models_apart():
    from src.eval.aggregate import aggregate

    def row(model, exact, run_index=0):
        return {"run_id": "20261201T000000Z-x", "task_id": "t1", "type": "spatial_inference", "preset": "easy",
                "split": "real", "version": "v1", "format": "en", "model": model, "temperature": None,
                "run_index": run_index, "exact": exact, "question": "Q?", "gold": "UKI", "predicted": "UKI"}

    result = aggregate([row("gpt-4o-mini", 0), row("gpt-5.2", 1)], {"UKI": {"name": "London"}})
    by_model = {cell["model"]: cell["mean"] for cell in result["overall"]}
    assert by_model == {"gpt-4o-mini": 0.0, "gpt-5.2": 1.0}
    assert [info["name"] for info in result["models"]] == ["gpt-4o-mini", "gpt-5.2"]
    assert {cell["model"] for cell in result["tasks"][0]["cells"]} == {"gpt-4o-mini", "gpt-5.2"}


def test_one_item_list_scores_like_the_value():
    entities = _entities()
    spatial = _task("spatial_inference__d2_x0_log__0000")
    gold_name = entities[spatial["answer"]]["name"]
    assert score_task(spatial, json.dumps({"answer": [gold_name]}), entities)["exact"] == 1
    missing = _task("not_determinable__d2_x0_log__0000")
    assert score_task(missing, json.dumps({"answer": ["CANNOT_DETERMINE"]}), entities)["exact"] == 1


def test_every_version_gets_the_same_instruction():
    """Only the ontology block may differ between versions."""
    entities = _entities()
    task = _task("category_inference__dx_x0_log__0000")
    prompts = {version: render_prompt(task, version, "en", entities) for version in ("v0", "v1", "v2")}
    for prompt in prompts.values():
        assert "Each place has exactly one type" in prompt
        assert "No inference rules" not in prompt
    for fmt in ("ttl", "json"):
        assert "No inference rules" not in render_prompt(task, "v1", fmt, entities)
    instruction = lambda prompt: prompt.split("\n", 1)[1].split("\n\n", 1)[0]
    assert instruction(prompts["v0"]) == instruction(prompts["v1"]) == instruction(prompts["v2"])


def test_scorer_tolerates_formatting_but_not_wrong_answers():
    from src.eval.score import _key

    entities = _entities()
    for field in ("name", "anon"):
        keys = [_key(record[field]) for record in entities.values()]
        assert len(keys) == len(set(keys)), f"two {field}s look the same to the scorer"
    spatial = _task("spatial_inference__d3_x25_shuf__0000")
    gold_name = entities[spatial["answer"]]["name"]
    loose = gold_name.replace("—", "-").lower()
    assert score_task(spatial, json.dumps({"answer": loose}), entities)["exact"] == 1
    missing = _task("not_determinable__d2_x0_log__0000")
    for text in ("Cannot determine", "cannot_determine", "CANNOT DETERMINE."):
        assert score_task(missing, json.dumps({"answer": text}), entities)["exact"] == 1
    assert score_task(missing, json.dumps({"answer": "CONTRADICTION"}), entities)["exact"] == 0
    category = _task("category_inference__dx_x0_log__0000")
    word = "yes" if category["answer"] else "no"
    assert score_task(category, json.dumps({"answer": word}), entities)["exact"] == 1
    combined = _task("combined_filter__d2_x0_log__0000")
    joined = ", ".join(entities[item]["name"] for item in combined["answer"])
    assert score_task(combined, json.dumps({"answer": joined}), entities)["exact"] == 1
