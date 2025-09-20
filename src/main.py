from __future__ import print_function
import os, base64, re
from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import InstalledAppFlow
from googleapiclient.discovery import build
from google.oauth2 import service_account
from email import policy
from email.parser import BytesParser
from bs4 import BeautifulSoup

# Escopos
SCOPES_GMAIL = ['https://www.googleapis.com/auth/gmail.modify']
SCOPES_SHEETS = ["https://www.googleapis.com/auth/spreadsheets"]

# Configuração Gmail
SERVICE_ACCOUNT_FILE_GMAIL = "../auth/token.json"
SAVE_DIR = "../data/eml_attachments"
os.makedirs(SAVE_DIR, exist_ok=True)

# Configuração da planilha
SERVICE_ACCOUNT_FILE_SHEETS = "../auth/service_account.json"  # credenciais service account
SPREADSHEET_ID = "1xKlt8Urn4yuUR5hYuC5Dax89US84d7IGmxRi8DeGQtc"  # pegue da URL do Google Sheets
RANGE_NAME = "Página1!A:C"  # ajuste para a aba/colunas


def authenticate_gmail():
    creds = None
    if os.path.exists(SERVICE_ACCOUNT_FILE_GMAIL):
        creds = Credentials.from_authorized_user_file(SERVICE_ACCOUNT_FILE_GMAIL, SCOPES_GMAIL)
    if not creds or not creds.valid:
        if creds and creds.expired and creds.refresh_token:
            creds.refresh(Request())
        else:
            flow = InstalledAppFlow.from_client_secrets_file('../auth/credentials.json', SCOPES_GMAIL)
            creds = flow.run_local_server(port=0)
        with open(SERVICE_ACCOUNT_FILE_GMAIL, 'w') as token:
            token.write(creds.to_json())
    return creds


def authenticate_sheets():
    creds = service_account.Credentials.from_service_account_file(
        SERVICE_ACCOUNT_FILE_SHEETS, scopes=SCOPES_SHEETS)
    return build('sheets', 'v4', credentials=creds)


def search_messages(service, query):
    results = service.users().messages().list(userId='me', q=query).execute()
    return results.get('messages', [])


def download_eml_attachments(service, msg_id):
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
    m = re.search(r'Nome\s*[:\-]?\s*(.+)', text, re.I)
    if m:
        out['nome'] = m.group(1).strip()
    m = re.search(r'(\d{1,2}/\d{1,2}/\d{4})', text)
    if m:
        out['data'] = m.group(1)
    m = re.search(r'Peso\s*[:\-]?\s*([\d\.,]+)', text, re.I)
    if m:
        out['peso'] = m.group(1)
    return out


def write_to_sheets(rows):
    service = authenticate_sheets()
    body = {"values": rows}
    result = service.spreadsheets().values().append(
        spreadsheetId=SPREADSHEET_ID,
        range=RANGE_NAME,
        valueInputOption="RAW",
        body=body
    ).execute()
    print(f"{result.get('updates').get('updatedCells')} células atualizadas no Google Sheets.")


def create_label(service, label_name="processed_eml"):
    labels = service.users().labels().list(userId='me').execute().get('labels', [])
    for l in labels:
        if l['name'] == label_name:
            return l['id']  # já existe
    label_body = {
        "name": label_name,
        "labelListVisibility": "labelShow",
        "messageListVisibility": "show"
    }
    label = service.users().labels().create(userId='me', body=label_body).execute()
    return label['id']


def add_label(service, msg_id, label_id):
    service.users().messages().modify(
        userId='me',
        id=msg_id,
        body={'addLabelIds': [label_id]}
    ).execute()


def main():
    creds = authenticate_gmail()
    gmail_service = build('gmail', 'v1', credentials=creds)

    # cria ou pega o ID da label "processed_eml"
    label_id = create_label(gmail_service, "processed_eml")

    # buscar emails não lidos com anexos .eml
    query = 'has:attachment filename:eml -label:processed_eml is:unread'
    msgs = search_messages(gmail_service, query)
    print(f"Encontradas {len(msgs)} mensagens com anexos .eml")

    rows = []
    for m in msgs:
        files = download_eml_attachments(gmail_service, m['id'])
        for f in files:
            data = extract_text_from_eml(f)
            fields = parse_fields(data['body'])
            if fields:
                rows.append([
                    fields.get('nome', ''),
                    fields.get('data', ''),
                    fields.get('peso', '')
                ])

        os.remove(f)

    if rows:
        write_to_sheets(rows)
        add_label(gmail_service, m['id'], label_id)
        print(f"Enviados {len(rows)} registros para a planilha.")
    else:
        print("Nenhum dado válido encontrado.")


if __name__ == '__main__':
    main()
