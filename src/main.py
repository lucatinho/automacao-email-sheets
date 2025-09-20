from __future__ import print_function
import os, base64, re, csv
from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import InstalledAppFlow
from googleapiclient.discovery import build
from email import policy
from email.parser import BytesParser
from bs4 import BeautifulSoup

# Escopo necessário para ler mensagens + anexos
SCOPES = ['https://www.googleapis.com/auth/gmail.readonly']

SAVE_DIR = "../data/eml_attachments"
os.makedirs(SAVE_DIR, exist_ok=True)


def authenticate():
    creds = None
    if os.path.exists('../auth/token.json'):
        creds = Credentials.from_authorized_user_file('../auth/token.json', SCOPES)
    if not creds or not creds.valid:
        if creds and creds.expired and creds.refresh_token:
            creds.refresh(Request())
        else:
            flow = InstalledAppFlow.from_client_secrets_file('../auth/credentials.json', SCOPES)
            creds = flow.run_local_server(port=0)
        with open('../auth/token.json', 'w') as token:
            token.write(creds.to_json())
    return creds


def search_messages(service, query):
    results = service.users().messages().list(userId='me', q=query).execute()
    return results.get('messages', [])


def download_eml_attachments(service, msg_id):
    """Baixa anexos .eml de um email específico"""
    msg = service.users().messages().get(userId='me', id=msg_id, format='full').execute()
    parts = msg['payload'].get('parts', [])
    saved_files = []

    def walk_parts(parts):
        for part in parts:
            if 'filename' in part and part['filename'].lower().endswith('.eml'):
                att_id = part['body'].get('attachmentId')
                if att_id:
                    att = service.users().messages().attachments().get(
                        userId='me', messageId=msg_id, id=att_id
                    ).execute()
                    data = base64.urlsafe_b64decode(att['data'].encode('UTF-8'))
                    filepath = os.path.join(SAVE_DIR, part['filename'])
                    with open(filepath, 'wb') as f:
                        f.write(data)
                    saved_files.append(filepath)
            # partes aninhadas
            if 'parts' in part:
                walk_parts(part['parts'])

    walk_parts(parts)
    return saved_files


def extract_text_from_eml(path):
    with open(path, "rb") as f:
        msg = BytesParser(policy=policy.default).parse(f)

    subj = msg['subject']
    frm = msg['from']
    date = msg['date']

    text_parts, html_parts = [], []
    for part in msg.walk():
        ctype = part.get_content_type()
        if ctype == 'text/plain' and not part.get_content_disposition():
            text_parts.append(part.get_content())
        elif ctype == 'text/html' and not part.get_content_disposition():
            html_parts.append(part.get_content())

    if text_parts:
        body = "\n".join(text_parts)
    elif html_parts:
        body = "\n".join(BeautifulSoup(h, 'html.parser').get_text(separator='\n') for h in html_parts)
    else:
        body = ""

    return {"subject": subj, "from": frm, "date": date, "body": body, "path": path}


def parse_fields(text):
    out = {}
    m = re.search(r'(?:Pedido|Order)\s*[:#]?\s*(\d{3,12})', text, re.I)
    if m:
        out['order_number'] = m.group(1)
    m = re.search(r'(\d{1,2}/\d{1,2}/\d{4})', text)
    if m:
        out['date_found'] = m.group(1)
    m = re.search(r'R\$[\s]*[\d\.,]+', text)
    if m:
        out['value'] = m.group(0)
    return out


def main():
    creds = authenticate()
    service = build('gmail', 'v1', credentials=creds)

    # buscar emails não lidos que contenham anexos .eml
    query = 'has:attachment filename:eml is:unread'
    msgs = search_messages(service, query)
    print(msgs)

    results = []
    for m in msgs:
        files = download_eml_attachments(service, m['id'])
        for f in files:
            data = extract_text_from_eml(f)
            fields = parse_fields(data['body'])
            row = {**data, **fields}
            results.append(row)

    keys = ['path', 'subject', 'from', 'date', 'order_number', 'date_found', 'value']
    with open('extracted.csv', 'w', newline='', encoding='utf-8') as cf:
        writer = csv.DictWriter(cf, fieldnames=keys)
        writer.writeheader()
        for r in results:
            writer.writerow({k: r.get(k, '') for k in keys})

    print(f"Baixados e processados {len(results)} anexos .eml.")


if __name__ == '__main__':
    main()
