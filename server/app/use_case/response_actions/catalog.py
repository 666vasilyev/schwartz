"""Дерево вариантов ответных действий и справочники параметров."""
from __future__ import annotations

from app.application.services.complaints.directions import list_directions
from app.application.services.response_actions import catalog as cat
from app.presentation.schemas.response_action import (
    ActionRead,
    CatalogResponse,
    OptionRead,
    ScenarioRead,
)


def execute() -> CatalogResponse:
    scenarios = []
    for scenario in cat.Scenario:
        actions = [
            ActionRead(
                code=a.code.value,
                title=a.title,
                description=a.description,
                deliverable=a.deliverable,
                prompt_name=a.prompt_name,
                default_channel=a.default_channel,
            )
            for a in cat.list_actions()
            if a.scenario == scenario
        ]
        scenarios.append(ScenarioRead(code=scenario.value, title=cat.scenario_title(scenario), actions=actions))
    return CatalogResponse(
        scenarios=scenarios,
        audiences=[OptionRead(code=o.code, title=o.title) for o in cat.AUDIENCES],
        channels=[OptionRead(code=o.code, title=o.title) for o in cat.CHANNELS],
        tones=[OptionRead(code=o.code, title=o.title) for o in cat.TONES],
        directions=[OptionRead(code=d.code, title=d.title) for d in list_directions()],
    )
