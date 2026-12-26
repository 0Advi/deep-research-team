"""How well the team works, in numbers that anybody can measure again (docs/evaluation.md).

    uv run python -m research_team.evals answers    # right answers: model alone, with search, team
    uv run python -m research_team.evals misquotes  # does the fact checker notice wrong statements?
    uv run python -m research_team.evals pairs      # the same, on a public test set
    uv run python -m research_team.evals attacks    # pages that give orders to AI
    uv run python -m research_team.evals harmless   # what the guard leaves out by mistake
    uv run python -m research_team.evals reports    # whole reports, to compare models and settings
    uv run python -m research_team.evals publish    # put the results into README.md and docs

They use the model that is chosen in the app, or the one after --model, such as ollama:qwen3:4b. All
but `reports` keep each result at once, so a long one can be stopped and goes on where it was.
"""
