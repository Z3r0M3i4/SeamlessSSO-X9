#!/usr/bin/env python3
"""
Seamless SSO X9 - Azure AD Email Enumerator
Created by: zeromeia
Baseado no módulo trevorspray com melhorias de stealth e controle
"""

import argparse
import json
import csv
import logging
import os
import random
import time
import sys
import requests
from pathlib import Path
from typing import List, Dict, Optional, Tuple
from datetime import datetime
from contextlib import suppress

# Configuração de logging
log = logging.getLogger("SeamlessSSO")
log.setLevel(logging.INFO)

# Handler para console
console_handler = logging.StreamHandler()
console_handler.setLevel(logging.INFO)
console_format = logging.Formatter('%(asctime)s [%(levelname)s] %(message)s', datefmt='%H:%M:%S')
console_handler.setFormatter(console_format)
log.addHandler(console_handler)


def atomic_write_json(file_path: str, data: Dict):
    """Grava JSON de forma atomica para evitar arquivos parcialmente escritos."""
    target = Path(file_path)
    temp_file = target.with_name(f".{target.name}.{os.getpid()}.tmp")

    try:
        with open(temp_file, 'w', encoding='utf-8') as f:
            json.dump(data, f, indent=2)
            f.flush()
            os.fsync(f.fileno())
        os.replace(temp_file, target)
    finally:
        with suppress(FileNotFoundError):
            temp_file.unlink()


class StatsManager:
    """Gerencia estatísticas em tempo real"""
    
    def __init__(self, stats_file: str):
        self.stats_file = stats_file
        self.start_time = time.time()
        self.data = {
            'start_time': datetime.now().isoformat(),
            'last_update': None,
            'total_tested': 0,
            'valid_count': 0,
            'invalid_count': 0,
            'error_count': 0,
            'throttle_count': 0,
            'consecutive_errors': 0,
            'emails_per_minute': 0.0,
            'eta_seconds': 0,
            'current_status': 'running'
        }
    
    def update(self, total_pending: int):
        """Atualiza estatísticas"""
        elapsed = time.time() - self.start_time
        if elapsed > 0:
            self.data['emails_per_minute'] = (self.data['total_tested'] / elapsed) * 60
            
        if self.data['emails_per_minute'] > 0 and total_pending > 0:
            self.data['eta_seconds'] = int((total_pending / self.data['emails_per_minute']) * 60)
        
        self.data['last_update'] = datetime.now().isoformat()
        self.save()
    
    def save(self):
        """Salva stats em arquivo"""
        try:
            atomic_write_json(self.stats_file, self.data)
        except Exception as e:
            log.debug(f"Erro ao salvar stats: {e}")
    
    def increment_valid(self):
        self.data['valid_count'] += 1
        self.data['total_tested'] += 1
        self.data['consecutive_errors'] = 0
    
    def increment_invalid(self):
        self.data['invalid_count'] += 1
        self.data['total_tested'] += 1
        self.data['consecutive_errors'] = 0
    
    def increment_error(self):
        self.data['error_count'] += 1
        self.data['consecutive_errors'] += 1
    
    def increment_throttle(self):
        self.data['throttle_count'] += 1
    
    def reset_consecutive_errors(self):
        self.data['consecutive_errors'] = 0


class CheckpointManager:
    """Gerencia o estado de execução para permitir continuação"""
    
    def __init__(self, checkpoint_file: str):
        self.checkpoint_file = checkpoint_file
        self.data = {
            'processed_emails': [],
            'results': [],
            'valid_users': [],
            'invalid_users': [],
            'last_position': 0,
            'total_requests': 0,
            'throttle_events': 0,
            'start_time': None,
            'last_update': None
        }
        self.load()

    @staticmethod
    def classify_result(result: Dict) -> str:
        """Normaliza resultados novos e legados para um estado explícito."""
        status = result.get('status')
        if status in {'valid', 'invalid', 'unknown', 'error'}:
            return status

        http_status = result.get('http_status', 0)
        if_exists = result.get('if_exists_result', -1)
        is_valid = result.get('valid')

        if http_status != 200:
            return 'error'
        if is_valid is True and if_exists in [0, 5, 6]:
            return 'valid'
        if is_valid is False and if_exists == 1:
            return 'invalid'
        return 'unknown'

    def normalize(self):
        """Migra checkpoints legados sem manter falhas como emails processados."""
        results = self.data.get('results')
        if not isinstance(results, list):
            results = []
            self.data['results'] = results

        processed_emails = []
        valid_users = []
        invalid_users = []

        for result in results:
            if not isinstance(result, dict):
                continue

            status = self.classify_result(result)
            result['status'] = status
            result['valid'] = True if status == 'valid' else False if status == 'invalid' else None

            email = result.get('email')
            if not email or status not in {'valid', 'invalid'} or email in processed_emails:
                continue

            processed_emails.append(email)
            if status == 'valid':
                valid_users.append(email)
            else:
                invalid_users.append(email)

        self.data['processed_emails'] = processed_emails
        self.data['valid_users'] = valid_users
        self.data['invalid_users'] = invalid_users
        self.data['last_position'] = len(processed_emails)
        self.data['total_requests'] = max(
            int(self.data.get('total_requests', 0)),
            len(results)
        )

    def load(self):
        """Carrega checkpoint existente"""
        if Path(self.checkpoint_file).exists():
            try:
                with open(self.checkpoint_file, 'r', encoding='utf-8') as f:
                    loaded_data = json.load(f)
                if not isinstance(loaded_data, dict):
                    raise ValueError("Checkpoint deve conter um objeto JSON")
                self.data.update(loaded_data)
                self.normalize()
                log.info(f"Checkpoint carregado: {len(self.data['processed_emails'])} emails processados")
            except Exception as e:
                log.error(f"Erro ao carregar checkpoint: {e}")
    
    def save(self):
        """Salva estado atual"""
        self.data['last_update'] = datetime.now().isoformat()
        try:
            atomic_write_json(self.checkpoint_file, self.data)
        except Exception as e:
            log.error(f"Erro ao salvar checkpoint: {e}")

    def add_result(self, email: str, is_valid: Optional[bool], outcome: str, if_exists: int,
                   status_code: int, message: str, proxy_used: str = None,
                   timestamp: Optional[str] = None) -> bool:
        """Adiciona resultado de validação com detalhes completos"""
        if outcome in {'valid', 'invalid'} and email in self.data['processed_emails']:
            return False

        result_entry = {
            'email': email,
            'valid': is_valid,
            'status': outcome,
            'if_exists_result': if_exists,
            'http_status': status_code,
            'message': message,
            'proxy_used': proxy_used,
            'timestamp': timestamp or datetime.now().isoformat()
        }

        self.data['results'].append(result_entry)
        self.data['total_requests'] += 1

        # Somente resultados definitivos bloqueiam uma nova tentativa futura.
        if outcome in {'valid', 'invalid'}:
            self.data['processed_emails'].append(email)

            if outcome == 'valid':
                self.data['valid_users'].append(email)
            else:
                self.data['invalid_users'].append(email)

            self.data['last_position'] += 1

        self.save()
        return True


class ProxyManager:
    """Gerencia lista de proxies e rotação"""
    
    def __init__(self, proxy_file: Optional[str] = None, test_proxies: bool = False):
        self.proxies = []
        self.current_proxy = None
        self.proxy_index = 0
        
        if proxy_file:
            self.load_proxies(proxy_file)
            if test_proxies and self.proxies:
                self.validate_proxies()
    
    def load_proxies(self, proxy_file: str):
        """Carrega lista de proxies do arquivo"""
        try:
            with open(proxy_file, 'r') as f:
                self.proxies = [line.strip() for line in f if line.strip()]
            log.info(f"Carregados {len(self.proxies)} proxies do arquivo")
            log.debug(f"Proxies carregados: {self.proxies}")
            random.shuffle(self.proxies)
        except Exception as e:
            log.error(f"Erro ao carregar proxies: {e}")
            sys.exit(1)
    
    def validate_proxies(self):
        """Testa proxies antes de usar"""
        log.info("Validando proxies...")
        valid_proxies = []
        
        for idx, proxy in enumerate(self.proxies, 1):
            log.debug(f"Testando proxy {idx}/{len(self.proxies)}: {proxy}")
            try:
                proxy_dict = {'http': proxy, 'https': proxy}
                response = requests.get(
                    'https://ifconfig.me',
                    proxies=proxy_dict,
                    timeout=10
                )
                if response.status_code == 200 and response.text.strip():
                    ip = response.text.strip()
                    log.info(f"  [OK] Proxy {idx}: {proxy} (IP: {ip})")
                    valid_proxies.append(proxy)
                else:
                    log.warning(f"  [FAIL] Proxy {idx}: {proxy} - Resposta inválida")
            except Exception as e:
                log.warning(f"  [FAIL] Proxy {idx}: {proxy} - {str(e)}")
                log.debug(f"Detalhes do erro: {e.__class__.__name__}")
        
        if not valid_proxies:
            log.error("Nenhum proxy funcional encontrado!")
            sys.exit(1)
        
        self.proxies = valid_proxies
        log.info(f"Total de proxies válidos: {len(self.proxies)}")
    
    def get_proxy(self, request_count: int, requests_per_ip: int) -> Optional[Dict[str, str]]:
        """Retorna proxy atual baseado no contador de requests"""
        if not self.proxies:
            return None
        
        should_rotate = (request_count % requests_per_ip) == 0
        
        if should_rotate or self.current_proxy is None:
            self.proxy_index = (request_count // requests_per_ip) % len(self.proxies)
            proxy_url = self.proxies[self.proxy_index]
            self.current_proxy = {'http': proxy_url, 'https': proxy_url}
            log.info(f"Rotacao de proxy: {proxy_url}")
            log.debug(f"Request count: {request_count}, Proxy index: {self.proxy_index}")
        
        return self.current_proxy


class UserAgentManager:
    """Gerencia User-Agents para rotação"""
    
    def __init__(self, user_agent: Optional[str] = None, ua_file: Optional[str] = None):
        self.user_agents = []
        self.fixed_ua = user_agent
        
        if ua_file:
            self.load_user_agents(ua_file)
        elif not user_agent:
            self.fixed_ua = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"
    
    def load_user_agents(self, ua_file: str):
        """Carrega User-Agents do arquivo"""
        try:
            with open(ua_file, 'r') as f:
                self.user_agents = [line.strip() for line in f if line.strip()]
            log.info(f"Carregados {len(self.user_agents)} User-Agents")
            log.debug(f"User-Agents: {self.user_agents[:3]}...")
        except Exception as e:
            log.error(f"Erro ao carregar User-Agents: {e}")
            sys.exit(1)
    
    def get_user_agent(self) -> str:
        """Retorna User-Agent (fixo ou aleatório)"""
        if self.fixed_ua:
            return self.fixed_ua
        return random.choice(self.user_agents) if self.user_agents else self.fixed_ua


class OutputManager:
    """Gerencia output incremental em tempo real"""

    def __init__(self, output_file: str, output_format: str):
        self.output_file = output_file
        self.output_format = output_format.lower()
        self.file_handle = None
        self.csv_writer = None
        self.json_results = []
        self.initialized = False

    @staticmethod
    def result_status(result: Dict) -> str:
        status = result.get('status')
        if status in {'valid', 'invalid', 'unknown', 'error'}:
            return status
        return CheckpointManager.classify_result(result)

    @staticmethod
    def status_label(status: str) -> str:
        return {
            'valid': '[VALID]',
            'invalid': '[INVALID]',
            'unknown': '[UNKNOWN]',
            'error': '[ERROR]'
        }[status]

    @staticmethod
    def csv_header() -> List[str]:
        return [
            'email', 'valid', 'if_exists_result', 'http_status',
            'proxy_used', 'message', 'timestamp'
        ]

    def txt_line(self, result: Dict) -> str:
        status = self.result_status(result)
        proxy = result.get('proxy_used', 'N/A')
        return (
            f"{result['email']} | {self.status_label(status)} | "
            f"IfExistsResult={result['if_exists_result']} | "
            f"HTTP={result['http_status']} | Proxy={proxy}\n"
        )

    def write_txt_row(self, file_handle, result: Dict):
        file_handle.write(self.txt_line(result))

    def csv_row_values(self, result: Dict) -> List:
        status = self.result_status(result)
        return [
            result['email'],
            status.upper(),
            result['if_exists_result'],
            result['http_status'],
            result.get('proxy_used', 'N/A'),
            result['message'],
            result['timestamp']
        ]

    def write_csv_row(self, writer, result: Dict):
        writer.writerow(self.csv_row_values(result))

    def json_document(self, checkpoint_data: Dict) -> Dict:
        statuses = [self.result_status(result) for result in self.json_results]
        return {
            'timestamp': datetime.now().isoformat(),
            'total_tested': len(self.json_results),
            'total_valid_users': statuses.count('valid'),
            'total_invalid_users': statuses.count('invalid'),
            'total_unknown': statuses.count('unknown'),
            'total_errors': statuses.count('error'),
            'stats': {
                'total_requests': checkpoint_data['total_requests'],
                'throttle_events': checkpoint_data['throttle_events']
            },
            'results': self.json_results
        }

    def write_json_output(self, checkpoint_data: Dict):
        atomic_write_json(self.output_file, self.json_document(checkpoint_data))

    @staticmethod
    def json_result_key(result: Dict) -> str:
        normalized = dict(result)
        status = CheckpointManager.classify_result(normalized)
        normalized['status'] = status
        normalized['valid'] = True if status == 'valid' else False if status == 'invalid' else None
        return json.dumps(normalized, sort_keys=True, ensure_ascii=False)

    def synchronize_history(self, results: List[Dict], checkpoint_data: Dict):
        """Acrescenta resultados ausentes sem remover conteúdo já existente."""
        output_path = Path(self.output_file)

        if self.output_format == 'json':
            existing_results = []
            if output_path.exists() and output_path.stat().st_size > 0:
                with open(output_path, 'r', encoding='utf-8') as f:
                    existing_data = json.load(f)
                if not isinstance(existing_data, dict) or not isinstance(existing_data.get('results'), list):
                    raise ValueError("Output JSON existente possui formato incompatível")
                existing_results = existing_data['results']

            result_keys = {self.json_result_key(result) for result in existing_results}
            self.json_results = list(existing_results)
            for result in results:
                result_key = self.json_result_key(result)
                if result_key not in result_keys:
                    self.json_results.append(dict(result))
                    result_keys.add(result_key)

            if results:
                self.write_json_output(checkpoint_data)
            return

        if self.output_format == 'csv':
            existing_rows = set()
            if output_path.exists() and output_path.stat().st_size > 0:
                with open(output_path, 'r', newline='', encoding='utf-8') as f:
                    reader = csv.reader(f)
                    rows = list(reader)
                if rows and rows[0] != self.csv_header():
                    raise ValueError("Output CSV existente possui cabeçalho incompatível")
                existing_rows = {tuple(row) for row in rows[1:]}

            needs_header = not output_path.exists() or output_path.stat().st_size == 0
            with open(output_path, 'a', newline='', encoding='utf-8') as f:
                writer = csv.writer(f)
                if needs_header:
                    writer.writerow(self.csv_header())
                for result in results:
                    row = tuple('' if value is None else str(value) for value in self.csv_row_values(result))
                    if row not in existing_rows:
                        writer.writerow(self.csv_row_values(result))
                        existing_rows.add(row)
                f.flush()
                os.fsync(f.fileno())
            return

        existing_lines = set()
        needs_separator = False
        if output_path.exists() and output_path.stat().st_size > 0:
            existing_lines = set(output_path.read_text(encoding='utf-8').splitlines())
            with open(output_path, 'rb') as f:
                f.seek(-1, os.SEEK_END)
                needs_separator = f.read(1) not in {b'\n', b'\r'}

        with open(output_path, 'a', encoding='utf-8') as f:
            if needs_separator:
                f.write('\n')
            for result in results:
                line = self.txt_line(result)
                if line.rstrip('\r\n') not in existing_lines:
                    f.write(line)
                    existing_lines.add(line.rstrip('\r\n'))
            f.flush()
            os.fsync(f.fileno())

    def initialize(self, checkpoint_data: Dict):
        """Inicializa o output sem truncar dados existentes."""
        if self.initialized:
            return

        history = checkpoint_data.get('results', [])
        self.synchronize_history(history, checkpoint_data)

        if self.output_format == 'csv':
            self.file_handle = open(self.output_file, 'a', newline='', encoding='utf-8')
            self.csv_writer = csv.writer(self.file_handle)
        elif self.output_format == 'txt':
            self.file_handle = open(self.output_file, 'a', encoding='utf-8')

        self.initialized = True

    def write_result(self, result: Dict, checkpoint_data: Dict):
        """Escreve resultado imediatamente no arquivo"""
        try:
            if self.output_format == 'txt':
                self.write_txt_row(self.file_handle, result)
                self.file_handle.flush()
                os.fsync(self.file_handle.fileno())
            elif self.output_format == 'csv':
                self.write_csv_row(self.csv_writer, result)
                self.file_handle.flush()
                os.fsync(self.file_handle.fileno())
            elif self.output_format == 'json':
                self.json_results.append(result)
                self.write_json_output(checkpoint_data)
        except Exception as e:
            log.error(f"Erro ao escrever resultado: {e}")

    def finalize(self, checkpoint_data: Dict):
        """Finaliza e sincroniza o arquivo de output."""
        if not self.initialized:
            return

        try:
            if self.output_format == 'json':
                self.write_json_output(checkpoint_data)

            if self.file_handle:
                self.file_handle.close()

            log.info(f"Resultados finalizados em: {self.output_file}")
        except Exception as e:
            log.error(f"Erro ao finalizar output: {e}")


class AzureADEnumerator:
    """Enumerador principal para Azure AD"""
    
    def __init__(self, args):
        self.args = args
        self.endpoint = "https://login.microsoftonline.com/common/GetCredentialType"
        self.session = requests.Session()
        
        # Managers
        self.checkpoint = CheckpointManager(args.checkpoint_file)
        self.proxy_manager = ProxyManager(args.proxy_list, args.test_proxies)
        self.ua_manager = UserAgentManager(args.user_agent, args.user_agent_file)
        self.stats = StatsManager(args.stats_file)
        self.output = OutputManager(args.output_file, args.output_format)
        
        # Controle de execução
        self.request_count = 0
        self.throttle_detected = False
        self.adaptive_sleep = args.sleep_time
        
        # Inicia timestamp se não existir
        if not self.checkpoint.data['start_time']:
            self.checkpoint.data['start_time'] = datetime.now().isoformat()
            self.checkpoint.save()
    
    def load_emails(self) -> List[str]:
        """Carrega lista de emails"""
        emails = []
        
        # Se fornecido --user-list, carrega usuários e adiciona domínio
        if self.args.user_list:
            if not self.args.domain:
                log.error("--domain é obrigatório quando usando --user-list")
                sys.exit(1)
            
            try:
                with open(self.args.user_list, 'r') as f:
                    users = [line.strip() for line in f if line.strip()]
                
                # Adiciona domínio aos usuários
                domain = self.args.domain if self.args.domain.startswith('@') else f"@{self.args.domain}"
                emails = [f"{user}{domain}" for user in users]
                
                log.info(f"Carregados {len(users)} usuarios do arquivo")
                log.info(f"Dominio aplicado: {domain}")
            
            except Exception as e:
                log.error(f"Erro ao carregar users: {e}")
                log.debug(f"Detalhes: {e.__class__.__name__}", exc_info=True)
                sys.exit(1)
        
        # Se fornecido --mail-list, carrega emails completos
        elif self.args.mail_list:
            try:
                with open(self.args.mail_list, 'r') as f:
                    emails = [line.strip() for line in f if line.strip()]
            except Exception as e:
                log.error(f"Erro ao carregar emails: {e}")
                log.debug(f"Detalhes: {e.__class__.__name__}", exc_info=True)
                sys.exit(1)
        
        else:
            log.error("Necessario fornecer --mail-list ou --user-list")
            sys.exit(1)
        
        # Remove emails já processados
        processed = set(self.checkpoint.data['processed_emails'])
        pending = [e for e in emails if e not in processed]
        
        log.info(f"Total de emails no arquivo: {len(emails)}")
        log.info(f"Emails ja processados: {len(processed)}")
        log.info(f"Emails pendentes: {len(pending)}")
        log.debug(f"Primeiros 5 emails: {pending[:5]}")
        
        return pending
    
    def check_user_with_retry(self, email: str) -> Tuple[Optional[bool], str, Dict, int, str]:
        """Verifica usuário com lógica de retry"""
        max_retries = self.args.max_retries
        retry_delay = self.args.retry_delay
        
        for attempt in range(max_retries):
            try:
                exists, msg, raw_data, status_code, proxy_used = self.check_user(email)
                
                # Somente resultados conclusivos encerram o ciclo de retry.
                if status_code == 200 and exists is not None:
                    return exists, msg, raw_data, status_code, proxy_used
                
                # Se não é último retry, tenta novamente
                if attempt < max_retries - 1:
                    log.warning(f"  Tentativa {attempt + 1}/{max_retries} falhou. Aguardando {retry_delay}s...")
                    time.sleep(retry_delay)
                else:
                    log.error(f"  Todas as {max_retries} tentativas falharam")
                    return exists, msg, raw_data, status_code, proxy_used
            
            except Exception as e:
                if attempt < max_retries - 1:
                    log.warning(f"  Excecao na tentativa {attempt + 1}/{max_retries}: {str(e)}")
                    log.debug(f"  Aguardando {retry_delay}s antes de retry...")
                    time.sleep(retry_delay)
                else:
                    log.error(f"  Todas as tentativas falharam com excecao: {str(e)}")
                    return None, f"Exception: {str(e)}", {}, 0, "N/A"
        
        return None, "Max retries exceeded", {}, 0, "N/A"
    
    def check_user(self, email: str) -> Tuple[Optional[bool], str, Dict, int, str]:
        """Verifica se usuário existe no Azure AD"""
        payload = {
            "username": email,
            "isOtherIdpSupported": "true",
            "checkPhones": "true",
            "isRemoteNGCSupported": "false",
            "isCookieBannerShown": "false",
            "isFidoSupported": "false",
            "originalRequest": ""
        }
        
        headers = {
            "Content-Type": "application/json",
            "User-Agent": self.ua_manager.get_user_agent()
        }
        
        log.debug(f"Headers: {headers}")
        log.debug(f"Payload: {payload}")
        
        # Obter proxy se configurado
        proxies = self.proxy_manager.get_proxy(
            self.request_count,
            self.args.number_requests_per_ip
        )
        
        proxy_str = "Direct" if not proxies else proxies.get('http', 'Unknown')
        
        if proxies:
            log.debug(f"Usando proxy: {proxies}")
        
        try:
            response = self.session.post(
                self.endpoint,
                json=payload,
                headers=headers,
                proxies=proxies,
                timeout=30
            )
            
            self.request_count += 1
            
            log.debug(f"Status code recebido: {response.status_code}")
            log.debug(f"Response headers: {dict(response.headers)}")
            
            if response.status_code == 200:
                data = response.json()
                log.debug(f"Response body: {json.dumps(data, indent=2)}")
                return self.parse_response(data, email, proxy_str)
            else:
                log.debug(f"Response text: {response.text}")
                return None, f"HTTP {response.status_code}", {}, response.status_code, proxy_str
                
        except requests.exceptions.Timeout as e:
            log.error(f"Timeout na requisicao para {email}")
            log.debug(f"Timeout exception: {str(e)}")
            return None, "Timeout", {}, 0, proxy_str
        except requests.exceptions.ProxyError as e:
            log.error(f"Erro de proxy para {email}")
            log.debug(f"Proxy exception: {str(e)}")
            return None, "Proxy Error", {}, 0, proxy_str
        except Exception as e:
            log.error(f"Erro na requisicao para {email}: {str(e)}")
            log.debug(f"Exception details: {e.__class__.__name__}", exc_info=True)
            return None, f"Exception: {str(e)}", {}, 0, proxy_str
    
    def parse_response(self, data: Dict, email: str, proxy_str: str) -> Tuple[Optional[bool], str, Dict, int, str]:
        """Analisa resposta do endpoint"""
        if_exists = data.get("IfExistsResult", -1)
        throttle = data.get("ThrottleStatus", 0)
        
        log.debug(f"IfExistsResult={if_exists}, ThrottleStatus={throttle}")
        
        # Detecta throttling
        if throttle != 0:
            self.handle_throttle(throttle)
        
        # Determina se usuário existe
        exists = None
        msg = ""
        
        if if_exists == 1:
            msg = "Usuario NAO existe"
            exists = False
        elif if_exists in [0, 5, 6]:
            msg = "USUARIO VALIDO"
            exists = True
        else:
            msg = f"Resultado desconhecido (IfExistsResult={if_exists})"
        
        return exists, msg, data, 200, proxy_str
    
    def handle_throttle(self, throttle_status: int):
        """Trata detecção de throttling"""
        self.checkpoint.data['throttle_events'] += 1
        self.stats.increment_throttle()
        self.checkpoint.save()
        
        log.warning("=" * 70)
        log.warning(f"THROTTLING DETECTADO! (ThrottleStatus={throttle_status})")
        log.warning("=" * 70)
        
        wait_time = self.args.throttling_time
        log.warning(f"Aguardando {wait_time}s antes de continuar...")
        time.sleep(wait_time)
        log.info("Retomando execucao...")
    
    def apply_rate_limiting(self):
        """Rate limiting inteligente baseado em erros consecutivos"""
        consecutive_errors = self.stats.data['consecutive_errors']
        
        # Se 3+ erros consecutivos, dobra o sleep temporariamente
        if consecutive_errors >= 3:
            multiplier = min(consecutive_errors - 2, 4)  # Max 4x
            adjusted_sleep = self.args.sleep_time * multiplier
            log.warning(f"Rate Limiting: {consecutive_errors} erros consecutivos detectados")
            log.warning(f"Sleep ajustado temporariamente: {self.args.sleep_time}s -> {adjusted_sleep}s")
            return adjusted_sleep
        
        return self.args.sleep_time
    
    def apply_jitter(self, base_sleep: float) -> float:
        """Aplica jitter aleatório baseado em porcentagem"""
        if self.args.jitter_percent > 0:
            # Calcula variação baseada na porcentagem
            max_jitter = base_sleep * (self.args.jitter_percent / 100.0)
            jitter = random.uniform(-max_jitter, max_jitter)
            final_sleep = base_sleep + jitter
            log.debug(f"Jitter aplicado: base={base_sleep}s, jitter={jitter:.2f}s, final={final_sleep:.2f}s")
            return max(0.5, final_sleep)
        return base_sleep
    
    def run_canary_test(self) -> bool:
        """Executa teste canary para detectar false positives"""
        if not self.args.canary_test:
            return True
        
        log.info("=" * 70)
        log.info("Executando CANARY TEST...")
        log.info("=" * 70)
        
        canary_email = self.args.canary_test
        log.info(f"Testando email canary: {canary_email}")
        
        exists, msg, raw_data, status_code, proxy_used = self.check_user_with_retry(canary_email)
        if_exists = raw_data.get("IfExistsResult", -1)
        
        log.info(f"  Status HTTP: {status_code}")
        log.info(f"  IfExistsResult: {if_exists}")
        log.info(f"  Resultado: {msg}")
        
        # Canary DEVE retornar inválido (IfExistsResult=1)
        if exists or if_exists != 1:
            log.error("=" * 70)
            log.error("ALERTA: Canary test FALHOU!")
            log.error("Email obviamente invalido foi detectado como valido")
            log.error("Microsoft pode estar retornando falsos positivos")
            log.error("=" * 70)
            
            response = input("\nContinuar mesmo assim? (y/n): ")
            if response.lower() != 'y':
                log.info("Execucao abortada pelo usuario")
                sys.exit(0)
            return False
        else:
            log.info("=" * 70)
            log.info("Canary test: OK")
            log.info("=" * 70)
            return True
    
    def enumerate_batch(self, emails: List[str]):
        """Processa lista de emails"""
        total = len(emails)
        
        log.info("=" * 70)
        log.info("Iniciando enumeracao...")
        log.info("=" * 70)
        
        for idx, email in enumerate(emails, 1):
            # Sleep entre requisições com rate limiting e jitter
            if idx > 1:
                base_sleep = self.apply_rate_limiting()
                sleep_time = self.apply_jitter(base_sleep)
                log.debug(f"Aguardando {sleep_time:.2f}s antes da proxima requisicao")
                time.sleep(sleep_time)
            
            # Status de progresso
            progress = f"[{idx}/{total}]"
            log.info(f"\n{progress} Testando: {email}")
            
            exists, msg, raw_data, status_code, proxy_used = self.check_user_with_retry(email)
            
            # Extrai IfExistsResult
            if_exists = raw_data.get("IfExistsResult", -1)

            if exists is True:
                outcome = 'valid'
            elif exists is False:
                outcome = 'invalid'
            elif status_code == 200:
                outcome = 'unknown'
            else:
                outcome = 'error'

            # Log detalhado do resultado
            status_indicator = OutputManager.status_label(outcome)
            log.info(f"  Status HTTP: {status_code}")
            log.info(f"  IfExistsResult: {if_exists}")
            log.info(f"  Proxy: {proxy_used}")
            log.info(f"  Resultado: {status_indicator} - {msg}")

            # Atualiza stats
            if outcome == 'valid':
                self.stats.increment_valid()
            elif outcome == 'invalid':
                self.stats.increment_invalid()
            else:
                self.stats.increment_error()

            # Salva resultado
            result = {
                'email': email,
                'valid': exists,
                'status': outcome,
                'if_exists_result': if_exists,
                'http_status': status_code,
                'message': msg,
                'proxy_used': proxy_used,
                'timestamp': datetime.now().isoformat()
            }

            # Salva em checkpoint e output incrementalmente
            recorded = self.checkpoint.add_result(
                email, exists, outcome, if_exists, status_code, msg,
                proxy_used, result['timestamp']
            )
            if recorded:
                self.output.write_result(result, self.checkpoint.data)

            # Atualiza stats a cada request
            self.stats.update(total - idx)
            
            # Stats periódicas no terminal
            if idx % 10 == 0:
                self.print_stats()
    
    def print_stats(self):
        """Exibe estatísticas de execução"""
        data = self.checkpoint.data
        stats = self.stats.data
        
        total = data['total_requests']
        valid = len(data['valid_users'])
        invalid = len(data['invalid_users'])
        
        log.info("-" * 70)
        log.info(
            f"STATS: {total} requests | [VALID] {valid} | [INVALID] {invalid} | "
            f"[ERROR/UNKNOWN] {stats['error_count']} | [THROTTLE] {data['throttle_events']}"
        )
        log.info(f"Velocidade: {stats['emails_per_minute']:.2f} emails/min | ETA: {stats['eta_seconds']}s")
        log.info(f"Erros consecutivos: {stats['consecutive_errors']}")
        log.info("-" * 70)
    
    def print_config_overview(self):
        """Exibe overview completo da configuração"""
        log.info("\n" + "=" * 70)
        log.info("CONFIGURACAO DA EXECUCAO")
        log.info("=" * 70)
        
        # Input
        if self.args.mail_list:
            log.info(f"Input: Mail List - {self.args.mail_list}")
        elif self.args.user_list:
            log.info(f"Input: User List - {self.args.user_list}")
            log.info(f"Domain: {self.args.domain}")
        
        # Arquivos
        log.info(f"Output File: {self.args.output_file}")
        log.info(f"Output Format: {self.args.output_format.upper()}")
        log.info(f"Checkpoint File: {self.args.checkpoint_file}")
        log.info(f"Stats File: {self.args.stats_file}")
        
        # Timing e Retry
        log.info(f"\nSleep Time: {self.args.sleep_time}s")
        if self.args.jitter_percent > 0:
            jitter_range = self.args.sleep_time * (self.args.jitter_percent / 100.0)
            min_sleep = self.args.sleep_time - jitter_range
            max_sleep = self.args.sleep_time + jitter_range
            log.info(f"Jitter: {self.args.jitter_percent}% (Range: {min_sleep:.1f}s - {max_sleep:.1f}s)")
        log.info(f"Throttling Time: {self.args.throttling_time}s")
        log.info(f"Max Retries: {self.args.max_retries}")
        log.info(f"Retry Delay: {self.args.retry_delay}s")
        
        # Canary
        if self.args.canary_test:
            log.info(f"\nCanary Test: HABILITADO")
            log.info(f"  Email Canary: {self.args.canary_test}")
        else:
            log.info(f"\nCanary Test: DESABILITADO")
        
        # User-Agent
        if self.args.user_agent:
            log.info(f"\nUser-Agent: Fixo")
            log.debug(f"  UA: {self.args.user_agent}")
        elif self.args.user_agent_file:
            log.info(f"\nUser-Agent: Rotacao")
            log.info(f"  Total UAs: {len(self.ua_manager.user_agents)}")
        else:
            log.info(f"\nUser-Agent: Padrao")
        
        # Proxies
        if self.args.proxy_list:
            log.info(f"\nProxies: Habilitado")
            log.info(f"  Total Proxies: {len(self.proxy_manager.proxies)}")
            log.info(f"  Requests per IP: {self.args.number_requests_per_ip}")
            log.info(f"  Test Proxies: {'Sim' if self.args.test_proxies else 'Nao'}")
        else:
            log.info(f"\nProxies: Desabilitado")
        
        # Estado do checkpoint
        if self.checkpoint.data['processed_emails']:
            log.info(f"\nCheckpoint Detectado:")
            log.info(f"  Emails Processados: {len(self.checkpoint.data['processed_emails'])}")
            log.info(f"  Usuarios Validos: {len(self.checkpoint.data['valid_users'])}")
            log.info(f"  Usuarios Invalidos: {len(self.checkpoint.data['invalid_users'])}")
        
        log.info("=" * 70 + "\n")
    
    def run(self):
        """Execução principal"""
        # Exibe overview da configuração
        self.print_config_overview()
        
        # Executa canary test se configurado
        self.run_canary_test()
        
        emails = self.load_emails()

        if not emails:
            log.info("Todos os emails ja foram processados!")
            if self.checkpoint.data['results']:
                self.output.initialize(self.checkpoint.data)
                self.output.finalize(self.checkpoint.data)
            return

        # O output só é aberto depois do canary e da leitura completa do input.
        self.output.initialize(self.checkpoint.data)

        try:
            self.enumerate_batch(emails)
        except KeyboardInterrupt:
            log.warning("\nInterrompido pelo usuario")
        finally:
            log.info("\n" + "=" * 70)
            log.info("RESUMO FINAL")
            log.info("=" * 70)
            self.print_stats()
            self.output.finalize(self.checkpoint.data)
            log.info("=" * 70)
            log.info("Execucao finalizada")
            log.info("=" * 70 + "\n")


def print_banner():
    """Exibe banner do tool"""
    banner = """
╔═══════════════════════════════════════════════════════════════════════╗
║                                                                       ║
║                     SEAMLESS SSO X9                                   ║
║                  Azure AD Email Enumerator                            ║
║                                                                       ║
║                    Created by: zeromeia                               ║
║                                                                       ║
╚═══════════════════════════════════════════════════════════════════════╝
    """
    print(banner)


def validate_path_collisions(args, parser):
    """Impede que arquivos graváveis sobrescrevam inputs ou uns aos outros."""
    writable_paths = {
        '--output-file': args.output_file,
        '--checkpoint-file': args.checkpoint_file,
        '--stats-file': args.stats_file
    }
    input_paths = {
        '--mail-list': args.mail_list,
        '--user-list': args.user_list,
        '--proxy-list': args.proxy_list,
        '--user-agent-file': args.user_agent_file,
        'script': __file__,
        'requirements': Path(__file__).with_name('requirements.txt')
    }

    def normalize(path_value) -> str:
        return str(Path(path_value).expanduser().resolve()).casefold()

    writable_items = list(writable_paths.items())
    for index, (left_name, left_path) in enumerate(writable_items):
        for right_name, right_path in writable_items[index + 1:]:
            if normalize(left_path) == normalize(right_path):
                parser.error(f"{left_name} e {right_name} não podem apontar para o mesmo arquivo")

        for input_name, input_path in input_paths.items():
            if input_path and normalize(left_path) == normalize(input_path):
                parser.error(f"{left_name} não pode sobrescrever o arquivo usado por {input_name}")


def main():
    parser = argparse.ArgumentParser(
        description='Seamless SSO X9 - Azure AD Email Enumerator',
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
EXEMPLOS DE USO:

  # Básico com lista de emails
  python3 %(prog)s --mail-list emails.txt

  # Com lista de usuários e domínio
  python3 %(prog)s --user-list users.txt --domain company.com

  # Com proxies e teste de validação
  python3 %(prog)s --mail-list emails.txt --proxy-list proxies.txt --test-proxies

  # Com canary test para detectar false positives
  python3 %(prog)s --mail-list emails.txt --canary-test invaliduser999@domain.com

  # Configuração completa
  python3 %(prog)s --mail-list emails.txt \\
    --sleep-time 3 --jitter-percent 25 --throttling-time 600 \\
    --max-retries 3 --retry-delay 8 \\
    --output-file results.json --output-format json \\
    --proxy-list proxies.txt --number-requests-per-ip 15 \\
    --test-proxies --canary-test fake@invalid.com \\
    --user-agent-file user_agents.txt --debug

FUNCIONALIDADES:

  RETRY LOGIC:
    Quando uma requisição falha (timeout, erro de rede), o script automaticamente
    tenta novamente até --max-retries vezes, aguardando --retry-delay segundos
    entre cada tentativa. Isso evita perder validações por falhas temporárias.

  RATE LIMITING INTELIGENTE:
    O script monitora erros consecutivos. Se detectar 3+ falhas seguidas, 
    automaticamente aumenta o tempo de sleep entre requisições para evitar
    sobrecarga e possível bloqueio. O sleep volta ao normal após sucesso.

  CANARY TEST:
    Valida um email obviamente inválido antes de iniciar. Se o canary for 
    detectado como válido, significa que a Microsoft está retornando falsos
    positivos e os resultados não serão confiáveis. O script alerta e permite
    abortar a execução.
    Exemplo: --canary-test invaliduser12345@nonexistentdomain999.com

  OUTPUT INCREMENTAL:
    Todos os resultados são salvos IMEDIATAMENTE após cada validação, tanto
    no arquivo de output quanto no checkpoint. Se o script crashar, você não
    perde nenhum progresso.

  STATS EM TEMPO REAL:
    Arquivo .stats é atualizado a cada requisição com estatísticas como:
    velocidade (emails/min), ETA, contadores, erros consecutivos. Você pode
    monitorar o progresso em tempo real consultando este arquivo.

  JITTER NO SLEEP:
    Adiciona aleatoriedade ao tempo entre requisições baseado em porcentagem.
    Exemplo: --sleep-time 10 --jitter-percent 20
    Resultado: sleep varia entre 8s e 12s (10 ± 20%%)
    Torna o padrão de requisições menos detectável e mais orgânico.
    Use 10-30%% para aleatoriedade sutil, 40-50%% para variação maior.
        """
    )
    
    # Input - Grupo mutuamente exclusivo
    input_group = parser.add_mutually_exclusive_group(required=True)
    input_group.add_argument('--mail-list',
                        help='Arquivo contendo emails completos (um por linha)')
    input_group.add_argument('--user-list',
                        help='Arquivo contendo apenas usernames (requer --domain)')
    
    # Domain (obrigatório com --user-list)
    parser.add_argument('--domain',
                        help='Domínio a ser adicionado aos usernames (ex: company.com ou @company.com)')
    
    # Controle de timing
    parser.add_argument('--sleep-time', type=float, default=2.0,
                        help='Tempo de espera entre requisições em segundos (padrão: 2.0)')
    parser.add_argument('--jitter-percent', type=int, default=0,
                        help='Porcentagem de aleatoriedade aplicada ao sleep-time (0-100). Ex: sleep=10s jitter=20 -> range 8-12s (padrão: 0)')
    parser.add_argument('--throttling-time', type=int, default=300,
                        help='Tempo de espera quando Microsoft detecta throttling (ThrottleStatus != 0) em segundos (padrão: 300)')
    
    # Retry Logic
    parser.add_argument('--max-retries', type=int, default=3,
                        help='Número máximo de tentativas por email em caso de falha (padrão: 3)')
    parser.add_argument('--retry-delay', type=int, default=8,
                        help='Tempo de espera entre retries em segundos (padrão: 8)')
    
    # Canary Test
    parser.add_argument('--canary-test',
                        help='Email obviamente inválido para validar confiabilidade dos resultados (ex: fake999@invalid.com)')
    
    # Output
    parser.add_argument('--output-file', default='valid_users.txt',
                        help='Nome do arquivo de saída (padrão: valid_users.txt)')
    parser.add_argument('--output-format', choices=['txt', 'csv', 'json'], default='txt',
                        help='Formato do arquivo de saída: txt, csv ou json (padrão: txt)')
    
    # Checkpoint e Stats
    parser.add_argument('--checkpoint-file', default='enumeration.checkpoint',
                        help='Arquivo de checkpoint para continuar execução interrompida (padrão: enumeration.checkpoint)')
    parser.add_argument('--stats-file', default='enumeration.stats',
                        help='Arquivo de estatísticas em tempo real (padrão: enumeration.stats)')
    
    # User-Agent
    parser.add_argument('--user-agent', 
                        help='User-Agent fixo para todas as requisições')
    parser.add_argument('--user-agent-file', 
                        help='Arquivo com User-Agents para rotação aleatória (um por linha)')
    
    # Proxies
    parser.add_argument('--proxy-list', 
                        help='Arquivo com lista de proxies no formato http://IP:PORT (um por linha)')
    parser.add_argument('--number-requests-per-ip', type=int, default=10,
                        help='Número de requisições antes de rotacionar para próximo proxy (padrão: 10)')
    parser.add_argument('--test-proxies', action='store_true',
                        help='Valida todos os proxies antes de iniciar a enumeração')
    
    # Debug
    parser.add_argument('--debug', action='store_true',
                        help='Habilita modo debug com verbosidade ampliada para troubleshooting')
    
    args = parser.parse_args()
    
    # Validação: --user-list requer --domain
    if args.user_list and not args.domain:
        parser.error("--user-list requer que --domain seja especificado")

    validate_path_collisions(args, parser)
    
    # Configura nível de log baseado em debug
    if args.debug:
        log.setLevel(logging.DEBUG)
        for handler in log.handlers:
            handler.setLevel(logging.DEBUG)
        log.debug("Modo DEBUG habilitado")
    
    # Banner
    print_banner()
    
    # Aviso sobre confiabilidade
    log.warning("AVISO: Este metodo pode ser detectado pela Microsoft")
    log.warning("Apos muitas requisicoes, resultados podem ser nao confiaveis")
    log.warning("Use --canary-test para validar confiabilidade dos resultados\n")
    
    enumerator = AzureADEnumerator(args)
    enumerator.run()


if __name__ == '__main__':
    main()
