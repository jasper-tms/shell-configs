#!/usr/bin/env python3
"""
Read your private YouTube data through the official API, using OAuth.

OAuth gives this script only the permission that was approved for it (reading
YouTube data), and access can be revoked at any time at
https://myaccount.google.com/connections. Approving takes a browser, once:

    python3 youtube_oauth_api.py --account <email> authorize

That uses the OAuth client file downloaded from the Google Cloud console, kept
at ~/.config/google-oauth/client_secret.json, and saves the approval next to
it as youtube.readonly_<account>.json, readable only by its owner.
Copy that file to another computer, such as a server, and it works there too,
with no browser. Its contents are never printed, returned, or
included in error messages.

Use as a module (the account is chosen as for youtube_data_api.py):

    import youtube_data_api, youtube_oauth_api
    youtube_data_api.account = '<email>'
    subscriptions = youtube_oauth_api.subscriptions()

Only the Python standard library is used.
"""

import argparse
import base64
import hashlib
import http.server
import json
import os
import secrets
import sys
import urllib.error
import urllib.parse
import urllib.request
import webbrowser
from typing import Iterator

import youtube_data_api

CREDENTIALS_FOLDER = os.path.expanduser('~/.config/google-oauth')
CLIENT_SECRET_PATH = os.path.join(CREDENTIALS_FOLDER, 'client_secret.json')
SCOPE = 'https://www.googleapis.com/auth/youtube.readonly'
AUTHORIZATION_URL = 'https://accounts.google.com/o/oauth2/v2/auth'
TOKEN_URL = 'https://oauth2.googleapis.com/token'

_access_tokens = {}


class YouTubeOAuthError(Exception):
    """
    A missing, expired or revoked approval, or a failed request. Never
    contains credentials.
    """


def credentials_path() -> str:
    """
    Return the path of the chosen account's credentials file.
    """
    if not youtube_data_api.account:
        raise YouTubeOAuthError('No account chosen. Pass --account <email>, set'
                                ' youtube_data_api.account, or set YOUTUBE_ACCOUNT')
    name = youtube_data_api.key_variable_name(youtube_data_api.account)
    # Named after the permission, so approvals for other permissions can sit
    # in the same folder
    return os.path.join(CREDENTIALS_FOLDER, SCOPE.rsplit('/', 1)[-1] + '_'
                        + name.removeprefix('YOUTUBE_API_KEY_') + '.json')


def request_token(parameters: dict) -> dict:
    """
    Ask Google for tokens. For internal use: never print the result.
    """
    try:
        with urllib.request.urlopen(TOKEN_URL, urllib.parse.urlencode(parameters).encode(),
                                    timeout=60) as response:
            return json.load(response)
    except urllib.error.HTTPError as error:
        try:
            reason = json.load(error).get('error')
        except ValueError:
            reason = error.reason
        if reason == 'invalid_grant':
            reason = ('invalid_grant: the approval expired or was revoked. Run'
                      ' `youtube_oauth_api.py authorize` again')
        raise YouTubeOAuthError(f'Google refused to give a token: {reason}') from None
    except urllib.error.URLError as error:
        raise YouTubeOAuthError(f'network error: {error.reason}') from None


def authorize(client_secret_path: str = CLIENT_SECRET_PATH) -> str:
    """
    Have the user approve read-only access in the browser, and save the result.

    Parameters
    ----------
    client_secret_path : str
        The JSON file downloaded from the Google Cloud console when creating
        an OAuth client of type 'Desktop app'.

    Returns
    -------
    str
        The path of the saved credentials file.
    """
    path = credentials_path()
    with open(client_secret_path) as file:
        client = json.load(file).get('installed')
    if not client:
        raise YouTubeOAuthError("That file is not for an OAuth client of type 'Desktop app'")

    answer = {}

    class AnswerHandler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            query = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
            if 'state' in query:
                answer.update({name: values[0] for name, values in query.items()})
            self.send_response(200)
            self.send_header('Content-Type', 'text/plain')
            self.end_headers()
            self.wfile.write(b'Done. You can close this tab and go back to the terminal.')

        def log_message(self, *arguments):
            # The default would print the address, which contains the code
            pass

    state = secrets.token_urlsafe(32)
    verifier = secrets.token_urlsafe(64)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip('=')
    with http.server.HTTPServer(('127.0.0.1', 0), AnswerHandler) as server:
        redirect_uri = f'http://127.0.0.1:{server.server_port}'
        url = AUTHORIZATION_URL + '?' + urllib.parse.urlencode({
            'client_id': client['client_id'], 'redirect_uri': redirect_uri,
            'response_type': 'code', 'scope': SCOPE, 'state': state,
            'code_challenge': challenge, 'code_challenge_method': 'S256',
            'access_type': 'offline', 'prompt': 'consent',
            'login_hint': youtube_data_api.account})
        print('Approve access in the browser. If no tab opened, open this address on this'
              f' computer:\n\n{url}\n', file=sys.stderr, flush=True)
        webbrowser.open(url)
        while not answer:
            server.handle_request()
    if answer['state'] != state:
        raise YouTubeOAuthError('The answer did not belong to this request; try again')
    if 'code' not in answer:
        raise YouTubeOAuthError(f"Access was not approved: {answer.get('error')}")

    tokens = request_token({'client_id': client['client_id'], 'client_secret': client['client_secret'],
                            'code': answer['code'], 'code_verifier': verifier,
                            'grant_type': 'authorization_code', 'redirect_uri': redirect_uri})
    if 'refresh_token' not in tokens or SCOPE not in tokens.get('scope', '').split():
        raise YouTubeOAuthError('Google did not give lasting read access to YouTube; try again and'
                                ' leave the YouTube permission ticked')
    os.makedirs(CREDENTIALS_FOLDER, mode=0o700, exist_ok=True)
    temporary_path = path + '.temporary'
    with open(os.open(temporary_path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), 'w') as file:
        json.dump({'client_id': client['client_id'], 'client_secret': client['client_secret'],
                   'refresh_token': tokens['refresh_token'], 'scope': SCOPE}, file)
    os.replace(temporary_path, path)
    return path


def access_token() -> str:
    """
    Return a short-lived access token. For internal use: never print it.
    """
    path = credentials_path()
    if path not in _access_tokens:
        if not os.path.exists(path):
            raise YouTubeOAuthError(f'{path} does not exist. Run `youtube_oauth_api.py authorize`,'
                                    ' or copy the file from a computer where that was done')
        with open(path) as file:
            credentials = json.load(file)
        _access_tokens[path] = request_token({
            'client_id': credentials['client_id'], 'client_secret': credentials['client_secret'],
            'refresh_token': credentials['refresh_token'], 'grant_type': 'refresh_token'})['access_token']
    return _access_tokens[path]


def request(resource: str, **parameters) -> dict:
    """
    Make one GET request as the approving account, such as
    request('channels', part='snippet', mine='true'), and return the parsed
    response.
    """
    url = youtube_data_api.API_ROOT + resource + '?' + urllib.parse.urlencode(
        {name: value for name, value in parameters.items() if value is not None})
    http_request = urllib.request.Request(url, headers={'Authorization': 'Bearer ' + access_token()})
    try:
        with urllib.request.urlopen(http_request, timeout=60) as response:
            return json.load(response)
    except urllib.error.HTTPError as error:
        try:
            message = json.load(error)['error']['message']
        except (ValueError, KeyError, TypeError):
            message = error.reason
        raise YouTubeOAuthError(f'{resource}: HTTP {error.code}: {message}') from None
    except urllib.error.URLError as error:
        raise YouTubeOAuthError(f'{resource}: network error: {error.reason}') from None


def paged_items(resource: str, **parameters) -> Iterator[dict]:
    """
    Yield the items of a list request, across all pages.
    """
    page_token = None
    while True:
        response = request(resource, maxResults=50, pageToken=page_token, **parameters)
        yield from response.get('items', [])
        page_token = response.get('nextPageToken')
        if not page_token:
            return


def subscriptions() -> list[dict]:
    """
    Return every channel subscription with the exact UTC time it was made.
    Costs 1 quota unit per 50.
    """
    return [{'channel_id': item['snippet']['resourceId']['channelId'],
             'name': item['snippet']['title'],
             'subscribed_at': item['snippet']['publishedAt']}
            for item in paged_items('subscriptions', part='snippet', mine='true', order='alphabetical')]


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Read your private YouTube data with OAuth. Prints JSON.")
    parser.add_argument('--account', help='Email address of the Google account'
                                          f' (default: ${youtube_data_api.ACCOUNT_VARIABLE})')
    commands = parser.add_subparsers(dest='command', required=True)
    authorize_parser = commands.add_parser('authorize', help='Approve access in the browser (once)')
    authorize_parser.add_argument('client_secret_path', nargs='?', default=CLIENT_SECRET_PATH,
                                  help='default: %(default)s')
    commands.add_parser('check', help='Show which channel the saved approval is for')
    commands.add_parser('subscriptions', help='List subscriptions with their exact dates')
    arguments = parser.parse_args()
    if arguments.account:
        youtube_data_api.account = arguments.account

    try:
        if arguments.command == 'authorize':
            print(f'Saved {authorize(arguments.client_secret_path)}', file=sys.stderr)
        if arguments.command == 'subscriptions':
            result = subscriptions()
        else:
            result = [channel['snippet']['title']
                      for channel in request('channels', part='snippet', mine='true').get('items', [])]
    except (YouTubeOAuthError, OSError) as error:
        sys.exit(f'ERROR: {error}')
    json.dump(result, sys.stdout, indent=2, ensure_ascii=False)
    print()


if __name__ == '__main__':
    main()
