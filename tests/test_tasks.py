"""The v1 task set is deterministic and its answers come from the reasoner."""

from src.reasoner import Reasoner, TYPE_LEVELS
from src.tasks.generate import build_tasks
from src.tasks.world import load_world


def _focus(task: dict) -> str:
    for index in task["proof_facts"]:
        subject, pred, _obj = task["facts"][index]
        if pred in {"within", "is_a"} and subject.startswith("P"):
            return subject
    raise AssertionError(f"no focus place in {task['task_id']}")


def test_tasks_cover_the_v1_grid_and_repeat():
    first, _entities = build_tasks()
    second, _entities = build_tasks()
    assert first == second
    real = [task for task in first if not task["anonymised"]]
    anon = [task for task in first if task["anonymised"]]
    assert len(real) == 4 * 3 * 4
    assert len(anon) == len(real)
    kinds = {task["type"] for task in real}
    assert kinds == {
        "spatial_inference",
        "category_inference",
        "combined_filter",
        "not_determinable",
    }
    for task in real:
        twin = next(item for item in anon if item["task_id"] == task["task_id"])
        assert twin["facts"] == task["facts"]
        assert twin["answer"] == task["answer"]
        assert twin["question"] != task["question"]
        assert "subclass_of" not in {fact[1] for fact in task["facts"]}
        assert task["context_mode"] == "crafted"
        proof = [task["facts"][index] for index in task["proof_facts"]]
        level_only = [
            fact for index, fact in enumerate(task["facts"])
            if index not in task["proof_facts"] and fact[1] == "is_a" and fact[2] in TYPE_LEVELS
        ]
        assert task["dials"]["distractors"] == len(task["facts"]) - len(proof) - len(level_only)
        if task["dials"]["order"] == "logical":
            assert task["facts"][: len(proof)] == proof
    undetermined = [task for task in real if task["type"] == "not_determinable"]
    assert {task["answer"] for task in undetermined} == {"CANNOT_DETERMINE"}
    sets = [task for task in real if task["answer_type"] == "set"]
    assert sets
    assert all(1 <= len(task["answer"]) <= 12 for task in sets)
    spatial = [task for task in real if task["type"] == "spatial_inference"]
    by_base: dict[str, list] = {}
    for task in spatial:
        by_base.setdefault(task["base_id"], []).append(task)
    for group in by_base.values():
        assert len({_focus(task) for task in group}) == 1
        hard = next(task for task in group if task["preset"] == "hard")
        assert hard["dials"] == {"depth": 4, "distractors": 100, "order": "shuffled"}
    categories = [task for task in real if task["type"] == "category_inference"]
    assert all(task["dials"]["depth"] is None for task in categories)


def test_every_region_in_a_task_has_its_level_stated():
    """The model must be able to tell a NUTS3 from a NUTS2 using the facts alone."""
    world = load_world()
    tasks, _entities = build_tasks()
    for task in tasks:
        typed = {fact[0] for fact in task["facts"] if fact[1] == "is_a" and fact[2] in TYPE_LEVELS}
        named = {entity for fact in task["facts"] for entity in (fact[0], fact[2]) if entity in world.levels}
        assert named <= typed, task["task_id"]


def test_answers_follow_from_the_facts_alone():
    """No level map: the reasoner sees exactly what the model sees, plus the category tree."""
    world = load_world()
    tasks, _entities = build_tasks()
    for task in tasks:
        if task["anonymised"] or task["type"] != "spatial_inference":
            continue
        reasoned = Reasoner([tuple(fact) for fact in task["facts"]] + world.ontology_facts)
        place = next(fact[0] for fact in task["facts"] if fact[1] == "within" and fact[0] not in world.levels
                     and task["facts"].index(fact) in task["proof_facts"])
        level = world.levels[task["answer"]]
        assert reasoned.region_at(place, level) == task["answer"], task["task_id"]


def test_every_entity_name_is_distinct():
    """A repeated name makes a fact ambiguous and a correct answer unscorable."""
    _tasks, entities = build_tasks()
    for field in ("name", "anon"):
        names = [record[field].casefold() for record in entities.values()]
        assert len(names) == len(set(names)), field


def test_category_questions_are_distinct_and_balanced():
    tasks, _entities = build_tasks()
    categories = [task for task in tasks if task["type"] == "category_inference" and not task["anonymised"]]
    assert len({task["question"] for task in categories}) == len(categories) == 12
    assert sum(task["answer"] is True for task in categories) == 6
