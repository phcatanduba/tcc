import csv
import re
from typing import List, Dict, Any, Tuple

# ===== Helpers de parsing =====

def limpa(s: str) -> str:
    return re.sub(r'\s+', ' ', s).strip()

def extrai_cep_cidade_uf(linha: str) -> Tuple[str, str, str]:
    """
    Ex.: "20031-170 - Rio de Janeiro - RJ" ou "20031-170 - Rio de Janeiro, RJ"
    Retorna (cep, cidade, uf) ou ('','','') se não casar.
    """
    s = limpa(linha)
    # formatos aceitos: "CEP - Cidade - UF" ou "CEP - Cidade, UF"
    m = re.match(r'(?i)\b(\d{5}-?\d{3})\b\s*-\s*([^,-]+)[,-]\s*([A-Z]{2})', s)
    if m:
        cep = m.group(1)
        cidade = limpa(m.group(2))
        uf = m.group(3).upper()
        return cep, cidade, uf
    return '', '', ''

def extrai_telefones(linha: str) -> List[str]:
    """
    Captura todos os telefones do tipo (21)2240-2669 etc, separados por vírgula.
    """
    s = limpa(linha)
    # remove prefixo "Telefones:" ou "Tel.:" se existir
    s = re.sub(r'(?i)^\s*(Telefones?|Tel\.?):\s*', '', s)
    tels = re.findall(r'\(\d{2}\)\d{4,5}-\d{4}', s)
    # também pega números móveis sem DDD se aparecerem juntos do fixo (ex: , 98420-7842)
    movs = re.findall(r'\b\d{5}-\d{4}\b', s)
    # Evita duplicar móvel quando já tem DDD
    for m in movs:
        if m not in s or any(m in t for t in tels):
            continue
        tels.append(m)
    return list(dict.fromkeys(tels))

def extrai_email(linha: str) -> str:
    s = limpa(linha)
    s = re.sub(r'(?i)^\s*E-mail:\s*', '', s)
    m = re.search(r'[\w\.-]+@[\w\.-]+\.\w+', s)
    return m.group(0) if m else ''

def eh_linha_telefone(l: str) -> bool:
    return bool(re.search(r'(?i)^\s*(Telefones?|Tel\.?):', l))

def eh_linha_email(l: str) -> bool:
    return bool(re.search(r'(?i)^\s*E-mail:', l))

def eh_linha_endereco(l: str) -> bool:
    # heurística: contém rua/avenida/largo/rodovia/estrada + nº/bairro
    return bool(re.search(r'(?i)\b(Rua|Avenida|Av\.|Largo|Praça|Estrada|Rodovia|Travessa|Tv\.|Alameda|Al\.)\b', l))

def eh_linha_cep(l: str) -> bool:
    return bool(re.search(r'\b\d{5}-?\d{3}\b', l))

def normaliza_cargo(l: str) -> Tuple[str, str]:
    """
    Converte linhas de clero:
    - "Pároco - Nome"
    - "Vigário Paroquial - Nome"
    - "Exercício do Ministério - Diácono Fulano"
    Retorna (cargo, nome)
    """
    s = limpa(l)
    # padrões comuns com " - "
    if ' - ' in s:
        cargo, nome = s.split(' - ', 1)
        return limpa(cargo), limpa(nome)
    # fallback: tenta capturar algo do tipo "Reitor - Padre Fulano ..."
    m = re.match(r'(?i)^(Pároco|Vigário Paroquial|Reitor|Diácono|Padre|Bispo|Monsenhor)\b.*', s)
    if m:
        return m.group(0).split(' ', 1)[0], s
    return 'Outro', s

# ===== Parser principal =====

def parse_paroquia_linhas(linhas: List[str]) -> Dict[str, Any]:
    """
    Recebe a lista de strings capturada da página de uma paróquia e retorna um dict com:
    - paroquia: dict (nome, forania, data_criacao, codigo, endereco, cep, cidade, uf, telefones[], email)
    - clero: List[dict]
    - locais_culto: List[dict]
    """
    # limpeza inicial
    L = [limpa(x) for x in linhas if limpa(x)]

    # marcadores de seção
    idx_locais = None
    for i, s in enumerate(L):
        if re.search(r'(?i)^Locais de culto', s):
            idx_locais = i
            break

    dados = {
        'paroquia': {
            'nome': '',
            'forania': '',
            'data_criacao': '',
            'codigo': '',
            'endereco': '',
            'cep': '',
            'cidade': '',
            'uf': '',
            'telefones': [],
            'email': ''
        },
        'clero': [],
        'locais_culto': []
    }

    # -------- Cabeçalho / bloco geral da paróquia --------
    bloco_paroquia = L if idx_locais is None else L[:idx_locais]
    # nome costuma vir na primeira linha
    if bloco_paroquia:
        dados['paroquia']['nome'] = bloco_paroquia[0]

    # varre linhas do bloco para capturar metadados
    for s in bloco_paroquia[1:]:
        if re.search(r'(?i)Forania', s):
            dados['paroquia']['forania'] = s
        elif re.search(r'(?i)Data\s*de\s*cria', s):
            dados['paroquia']['data_criacao'] = s.split(':', 1)[-1].strip()
        elif re.search(r'(?i)^Código', s):
            dados['paroquia']['codigo'] = s.split(':', 1)[-1].strip()
        elif eh_linha_email(s) and not dados['paroquia']['email']:
            dados['paroquia']['email'] = extrai_email(s)
        elif eh_linha_telefone(s):
            dados['paroquia']['telefones'].extend(extrai_telefones(s))
        elif eh_linha_endereco(s) and not dados['paroquia']['endereco']:
            dados['paroquia']['endereco'] = s
        elif eh_linha_cep(s) and not dados['paroquia']['cep']:
            cep, cidade, uf = extrai_cep_cidade_uf(s)
            dados['paroquia']['cep'], dados['paroquia']['cidade'], dados['paroquia']['uf'] = cep, cidade, uf
        elif re.search(r'(?i)^(Pároco|Vigário|Reitor|Exercício do Ministério|Diácono|Padre|Monsenhor)', s):
            cargo, nome = normaliza_cargo(s)
            dados['clero'].append({'cargo': cargo, 'nome': nome})

    # remove duplicatas de telefone
    dados['paroquia']['telefones'] = list(dict.fromkeys(dados['paroquia']['telefones']))

    # -------- Locais de culto --------
    if idx_locais is not None:
        bloco_locais = L[idx_locais + 1:]  # linhas após "Locais de culto"
        # cada local começa com um "título" (nome) seguido de 1..N linhas de endereço/cep/email/telefone/reitor
        i = 0
        while i < len(bloco_locais):
            nome_local = bloco_locais[i]
            # se a linha parecer "meta" (email/telefone/CEP) sem nome, pula
            if eh_linha_email(nome_local) or eh_linha_telefone(nome_local) or eh_linha_cep(nome_local) or eh_linha_endereco(nome_local):
                i += 1
                continue

            local = {
                'nome_local': nome_local,
                'endereco': '',
                'cep': '',
                'cidade': '',
                'uf': '',
                'email': '',
                'telefones': [],
                'reitor': ''
            }
            i += 1
            # consome linhas até próximo "título" (heurística: linha que não é email/telefone/cep/endereço
            # e não começa com 'Reitor -')
            while i < len(bloco_locais):
                s = bloco_locais[i]
                proximo_titulo = (
                    not eh_linha_email(s)
                    and not eh_linha_telefone(s)
                    and not eh_linha_cep(s)
                    and not eh_linha_endereco(s)
                    and not re.search(r'(?i)^Reitor\s*-', s)
                )
                if proximo_titulo:
                    break

                if eh_linha_endereco(s) and not local['endereco']:
                    local['endereco'] = s
                elif eh_linha_cep(s) and not local['cep']:
                    cep, cidade, uf = extrai_cep_cidade_uf(s)
                    local['cep'], local['cidade'], local['uf'] = cep, cidade, uf
                elif eh_linha_email(s) and not local['email']:
                    local['email'] = extrai_email(s)
                elif eh_linha_telefone(s):
                    local['telefones'].extend(extrai_telefones(s))
                elif re.search(r'(?i)^Reitor\s*-', s) and not local['reitor']:
                    # "Reitor - Padre Fulano"
                    local['reitor'] = s.split('-', 1)[-1].strip()
                i += 1

            # dedup telefones
            local['telefones'] = list(dict.fromkeys(local['telefones']))
            dados['locais_culto'].append(local)

    return dados

# ===== Salvamento =====

def salva_csvs(dados: Dict[str, Any], prefixo: str = "saida"):
    paroquia = dados['paroquia']
    clero = dados['clero']
    locais = dados['locais_culto']

    # 1) Paróquia (1 linha)
    with open(f"{prefixo}_paroquias.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["nome", "forania", "data_criacao", "codigo", "endereco", "cep", "cidade", "uf", "email", "telefones"])
        w.writerow([
            paroquia.get('nome',''),
            paroquia.get('forania',''),
            paroquia.get('data_criacao',''),
            paroquia.get('codigo',''),
            paroquia.get('endereco',''),
            paroquia.get('cep',''),
            paroquia.get('cidade',''),
            paroquia.get('uf',''),
            paroquia.get('email',''),
            "; ".join(paroquia.get('telefones', []))
        ])

    # 2) Clero (n linhas)
    with open(f"{prefixo}_clero.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["cargo", "nome"])
        for c in clero:
            w.writerow([c.get('cargo',''), c.get('nome','')])

    # 3) Locais de culto (n linhas)
    with open(f"{prefixo}_locais_culto.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["nome_local", "endereco", "cep", "cidade", "uf", "email", "telefones", "reitor"])
        for l in locais:
            w.writerow([
                l.get('nome_local',''),
                l.get('endereco',''),
                l.get('cep',''),
                l.get('cidade',''),
                l.get('uf',''),
                l.get('email',''),
                "; ".join(l.get('telefones', [])),
                l.get('reitor','')
            ])