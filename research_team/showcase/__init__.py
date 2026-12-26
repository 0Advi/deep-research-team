"""A demonstration that needs no server, no model and no installation.

    uv run python -m research_team.showcase record "Do heat pumps save money in cold climates?"
    uv run python -m research_team.showcase build
    uv run python -m research_team.showcase serve

`record` has the team do real research, and keeps everything that the page got to hear of it in
showcase/recordings. `build` puts these recordings behind the real page and writes a folder, site/,
that any web server can show, such as GitHub Pages. There the page works as in the app: it plays
back how each report was made, opens its quotes, and takes sources away. Only new questions need the
app.

Whole pages of the web are not in a recording, because they belong to others. The quotes are, each
with its source.
"""
