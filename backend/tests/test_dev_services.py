from devtools.dev_services import ai_service_command, business_api_command


def test_only_ai_service_disables_uvicorn_access_log() -> None:
    ai_command = ai_service_command()
    business_command = business_api_command()

    assert ai_command[-1] == "--no-access-log"
    assert "main:app" in ai_command
    assert "--no-access-log" not in business_command
    assert "app.main:app" in business_command
