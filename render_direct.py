"""Render a single Remotion composition by calling the renderer directly.
Bypasses the CLI to avoid caching issues and gives finer error control.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import sys
from pathlib import Path


async def render(props_path: Path, out_path: Path) -> None:
    # Import inside the function so that the syntax is checked first
    from remotion_renderer import bundle, render_media  # type: ignore

    composer_dir = Path("/workspace/OpenMontage/remotion-composer")
    entry_point = composer_dir / "src" / "index.tsx"
    out_path.parent.mkdir(parents=True, exist_ok=True)

    print(f"Bundling {entry_point} ...")
    bundle_result = await bundle(
        entry_point=str(entry_point),
        out_dir=None,
    )
    serve_url = bundle_result["serveUrl"]
    print(f"Bundled. Serve URL: {serve_url}")

    with props_path.open("r", encoding="utf-8") as f:
        props = json.load(f)

    print(f"Rendering to {out_path} ...")
    await render_media(
        serve_url=serve_url,
        output_location=str(out_path),
        composition_id="Explainer",
        input_props=props,
        codec="h264",
        browser_executable="/workspace/OpenMontage/remotion-composer/node_modules/.remotion/chrome-headless-shell/linux64/chrome-headless-shell-linux64/chrome-headless-shell",
        timeout_in_milliseconds=180_000,
        concurrency=1,
    )
    print("Done.")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--props", required=True, type=Path)
    parser.add_argument("--out", required=True, type=Path)
    args = parser.parse_args()
    asyncio.run(render(args.props, args.out))
    return 0


if __name__ == "__main__":
    sys.exit(main())
