from types import SimpleNamespace

import pytest

from app.cli import create_account


def test_web_user_account_login_and_duplicate_protection(client, monkeypatch):
    username = 'web-test-user'
    password = 'development-fixture-only'
    monkeypatch.setattr('getpass.getpass', lambda _: password)
    create_account(SimpleNamespace(username=username, role='user'))
    response = client.post('/api/v1/auth/login', json={'username': username, 'password': password})
    assert response.status_code == 200
    assert response.json()['user']['role'] == 'user'
    with pytest.raises(SystemExit, match='Account already exists'):
        create_account(SimpleNamespace(username=username, role='user'))
