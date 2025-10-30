import requests
import time
import csv
import helper
from bs4 import BeautifulSoup

BASE_URL = "https://www.arqrio.com.br/curia/ajaxParoquiasRecuperarDetalhes.php?id="

# ajuste o limite máximo de IDs que deseja testar
MAX_ID = 500  

output_file = "paroquias_arqrio.csv"

def parse_paroquia(html):
    """
    Extrai Nome, Endereço, Telefone e Email da resposta HTML.
    """
    soup = BeautifulSoup(html, "html.parser")
    text = soup.get_text("\n", strip=True)  # pega todo texto limpo

    # inicializa campos
    nome, endereco, telefone, email = "", "", "", ""

    # divide em linhas
    linhas = text.split("\n")
    print(helper.parse_paroquia_linhas(linhas))
    for linha in linhas:
        if "Paróquia" in linha or "Santuário" in linha:
            nome = linha.strip()
        elif "Endereço" in linha:
            endereco = linha.replace("Endereço:", "").strip()
        elif "Tel" in linha:
            telefone = linha.replace("Tel.:", "").strip()
        elif "E-mail" in linha:
            email = linha.replace("E-mail:", "").strip()

    return nome, endereco, telefone, email


def main():
    with open(output_file, "w", newline="", encoding="utf-8") as f:
        writer = csv.writer(f)
        writer.writerow(["ID", "Nome", "Endereço", "Telefone", "Email"])  # cabeçalho

        for i in range(1, MAX_ID + 1):
            url = f"{BASE_URL}{i}"
            r = requests.get(url)

            if r.status_code == 200 and r.text.strip():
                nome, endereco, telefone, email = parse_paroquia(r.text)

                if nome:  # só salva se achou paróquia
                    print(f"[OK] {i} → {nome}")
                    writer.writerow([i, nome, endereco, telefone, email])
                else:
                    print(f"[X] {i} sem dados úteis")
            else:
                print(f"[X] {i} inválido")

            time.sleep(1)  # respeita 1 req/s


if __name__ == "__main__":
    main()
