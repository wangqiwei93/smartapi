import asyncio

from smartapi.web.routers.cases import CaseValidateRequest, validate_case


def test_validate_case_reports_missing_variables_and_missing_assertions():
    result = asyncio.run(
        validate_case(
            CaseValidateRequest(
                content=(
                    "name: demo\n"
                    "variables:\n"
                    "  user_id: 1\n"
                    "steps:\n"
                    "  - name: query\n"
                    "    request:\n"
                    "      method: GET\n"
                    "      url: /users/${missing_id}\n"
                )
            )
        )
    )
    assert result["valid"] is True
    assert "missing_id" in result["missing_variables"]
    assert result["warnings"]
