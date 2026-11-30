import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app import create_app

app = create_app()
client = app.test_client()


def test_root_contract():
    response = client.get('/')
    assert response.status_code == 200
    assert response.get_json() == {'name': 'RevBid API', 'status': 'running'}


def test_auth_me_requires_bearer_token():
    response = client.get('/api/auth/me')
    assert response.status_code == 401
    assert response.get_json()['error']['code'] == 'UNAUTHENTICATED'


def test_invalid_registration_keeps_original_error_envelope():
    response = client.post('/api/auth/register', json={})
    assert response.status_code == 422
    payload = response.get_json()
    assert payload['error']['code'] == 'VALIDATION_ERROR'
    assert payload['error']['message'] == 'Please check the highlighted fields.'
    assert isinstance(payload['error']['details'], list)
