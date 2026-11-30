"""Load processed ground truth for task generation."""

from dataclasses import dataclass

import geopandas as gpd
import pandas as pd

from src.settings import ROOT, load_category_map, subcategory_parents

LEVELS = ["NUTS0", "NUTS1", "NUTS2", "NUTS3", "MUNI"]


@dataclass
class World:
    places: list[dict]
    regions: list[dict]
    levels: dict[str, str]
    parents: dict[str, str | None]
    names: dict[str, str]
    direct_facts: list[tuple[str, str, str]]
    ontology_facts: list[tuple[str, str, str]]
    entities: dict[str, dict]


def _clean_parent(value) -> str | None:
    if value is None or pd.isna(value):
        return None
    return str(value)


def load_world() -> World:
    regions_frame = gpd.read_parquet(ROOT / "data" / "processed" / "regions.parquet")
    places_frame = gpd.read_parquet(ROOT / "data" / "processed" / "places.parquet")
    facts_frame = pd.read_parquet(ROOT / "data" / "processed" / "facts.parquet")
    regions = [
        {
            "region_id": str(row.region_id),
            "name": str(row.name),
            "level": str(row.level),
            "parent_id": _clean_parent(row.parent_id),
        }
        for row in regions_frame.itertuples(index=False)
    ]
    places = [
        {
            "place_id": str(row.place_id),
            "name": str(row.name),
            "subcategory": str(row.subcategory),
            "muni_id": str(row.muni_id),
        }
        for row in places_frame.itertuples(index=False)
    ]
    triples = [(str(row.s), str(row.p), str(row.o)) for row in facts_frame.itertuples(index=False)]
    ontology = [triple for triple in triples if triple[1] == "subclass_of"]
    direct = [triple for triple in triples if triple[1] != "subclass_of"]
    display = display_names(places, regions)
    entities = {}
    for index, place in enumerate(sorted(places, key=lambda item: item["place_id"]), start=1):
        entities[place["place_id"]] = {"name": display[place["place_id"]], "anon": f"F{index:03d}", "kind": "place"}
    ordered_regions = sorted(regions, key=lambda item: (LEVELS.index(item["level"]), item["region_id"]))
    for index, region in enumerate(ordered_regions, start=1):
        entities[region["region_id"]] = {"name": display[region["region_id"]], "anon": f"U{index:03d}", "kind": "region"}
    names = {entity_id: record["name"] for entity_id, record in entities.items()}
    return World(
        places=places,
        regions=regions,
        levels={region["region_id"]: region["level"] for region in regions},
        parents={region["region_id"]: region["parent_id"] for region in regions},
        names=names,
        direct_facts=direct,
        ontology_facts=ontology,
        entities=entities,
    )


def number_repeats(items: list[tuple[str, str]], taken: set[str] | None = None) -> dict[str, str]:
    """Give every repeated name a neutral number, in id order: ``Lidl #1``, ``Lidl #2``.

    A name that is unique, and not already in ``taken``, is left as it is.
    The number says nothing about where the place is.
    """
    taken = {name.casefold() for name in (taken or set())}
    counts: dict[str, int] = {}
    for _entity_id, name in items:
        counts[name.casefold()] = counts.get(name.casefold(), 0) + 1
    seen: dict[str, int] = {}
    out = {}
    for entity_id, name in sorted(items):
        key = name.casefold()
        if counts[key] == 1 and key not in taken:
            out[entity_id] = name
            continue
        seen[key] = seen.get(key, 0) + 1
        out[entity_id] = f"{name} #{seen[key]}"
    return out


def _borough_name(name: str) -> str:
    return "City of Westminster" if name == "Westminster" else f"London Borough of {name}"


def display_names(places: list[dict], regions: list[dict]) -> dict[str, str]:
    """Names as the model sees them. Every entity gets a distinct name.

    Overture repeats chain names (16 "InPost", 5 "Lidl"), and ten boroughs share
    a name with their NUTS3 region. A repeated name makes a fact ambiguous and
    makes a correct answer unscorable, so a borough that shares its name with
    a NUTS region takes its official name, and repeated place names are numbered.
    """
    nuts_names = {region["name"].casefold() for region in regions if region["level"] != "MUNI"}
    out = {}
    for region in regions:
        name = region["name"]
        if region["level"] == "MUNI" and name.casefold() in nuts_names:
            name = _borough_name(name)
        out[region["region_id"]] = name
    out.update(number_repeats([(place["place_id"], place["name"]) for place in places], set(out.values())))
    return out


def category_of(subcategory: str) -> str:
    return subcategory_parents(load_category_map())[subcategory]
