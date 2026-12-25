from mcp.client import Client

from research_team.mcp_server import create_server


async def test_other_programs_can_research_and_read(deps, open_client):
    with open_client() as client:
        run = client.post(
            "/api/runs", json={"question": "Do heat pumps save money?", "auto_approve": True}
        ).json()
        for _ in client.get(f"/api/runs/{run['id']}/events").iter_lines():
            pass  # until it is done
    deps.library.add("lease.txt", b"The office lease ends in March.")
    steps = []

    async def progress(_step, _total, message):
        steps.append(message)

    async with Client(create_server(deps.settings, deps)) as client:

        async def call(tool, **arguments):
            result = await client.call_tool(tool, arguments, progress_callback=progress)
            return result.content[0].text

        assert "lease ends in March" in await call("search_documents", query="lease")
        listed = await call("list_reports")
        assert run["id"] in listed
        assert "## Sources" in await call("read_report", report_id=run["id"])
        assert "no finished report" in await call("read_report", report_id="nope")
        report = await call("research", question="Do heat pumps save money in winter?")
        assert report.startswith("# Do heat pumps save money in winter?") and "[1]" in report
        assert "Researching" in steps and "Writing the report" in steps
        settled = await call("research", question="Do they last?", settle_disagreements=True)
        assert settled.startswith("# Do they last?")
