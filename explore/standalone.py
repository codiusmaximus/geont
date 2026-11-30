"""Write a single-file copy of the explorer that opens from disk.

index.html loads its data with fetch(), which Chrome blocks for file:// pages.
This copy embeds every file the page fetches and answers those fetches from
memory, so it can be double-clicked, emailed, or opened offline. The map tiles
and Leaflet still come from the internet.

    python explore/standalone.py            # writes dist/geont.html
"""

import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "dist" / "geont.html"
PATTERNS = [
    "explore/data/*.json",
    "explore/data/*.geojson",
    "explore/data/runs/*.json",
    "tasks/entities.json",
    "tasks/real/*.json",
    "tasks/anon/*.json",
    "ontologies/*/*",
]

SHIM = """<script>
(() => {
  const files = %s;
  const realFetch = window.fetch.bind(window);
  window.fetch = (input, init) => {
    const url = typeof input === "string" ? input : input.url;
    const key = url.split("?")[0].replace(/^\\.\\//, "");
    if (key in files) {
      const type = key.endsWith(".json") || key.endsWith(".geojson") ? "application/json" : "text/plain";
      return Promise.resolve(new Response(files[key], { status: 200, headers: { "Content-Type": type } }));
    }
    if (location.protocol === "file:") {
      return Promise.resolve(new Response("not bundled: " + key, { status: 404 }));
    }
    return realFetch(input, init);
  };
})();
</script>
"""


def bundle() -> dict[str, str]:
    files = {}
    for pattern in PATTERNS:
        for path in sorted(ROOT.glob(pattern)):
            if path.is_file():
                files[path.relative_to(ROOT).as_posix()] = path.read_text(encoding="utf-8")
    return files


def main() -> None:
    page = (ROOT / "index.html").read_text(encoding="utf-8")
    files = bundle()
    # "</" inside a script would end the tag early.
    payload = json.dumps(files, ensure_ascii=False, separators=(",", ":")).replace("</", "<\\/")
    marker = "<head>"
    if marker not in page:
        raise SystemExit("index.html has no <head>")
    page = page.replace(marker, marker + "\n" + SHIM % payload, 1)
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(page, encoding="utf-8")
    print(f"{OUT.relative_to(ROOT)}: {len(files)} files embedded, {OUT.stat().st_size / 1e6:.1f} MB")


if __name__ == "__main__":
    main()
