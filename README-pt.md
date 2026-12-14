# Seamless SSO X9

Utilitário de enumeração de usuários no Azure AD / Microsoft Entra ID para avaliações de segurança autorizadas.

[Read in English](README.md)

## Visão geral

O Seamless SSO X9 verifica candidatos a User Principal Name (UPN) por meio do fluxo `GetCredentialType` do login da Microsoft e classifica cada tentativa como `VALID`, `INVALID`, `UNKNOWN` ou `ERROR`.

A ferramenta foi projetada para operações controladas de Red Team e pentest nas quais o operador precisa:

- Validar se usernames candidatos seguem um padrão real do tenant.
- Reduzir ruído antes de password spraying ou outros testes de identidade.
- Processar listas de usernames ou e-mails completos com rate limiting e jitter.
- Rotacionar proxies e valores de User-Agent.
- Retomar trabalhos interrompidos a partir de um checkpoint incremental.
- Detectar comportamento de enumeração não confiável utilizando uma conta canary.

Esse fluxo não é uma API de enumeração de diretório oficialmente suportada pela Microsoft. A Microsoft pode alterar, normalizar, limitar ou suprimir as respostas a qualquer momento. O canary aumenta a confiança, mas não garante a precisão.

## Por que esta abordagem é importante

A enumeração baseada em OneDrive é útil, mas depende de artefatos que podem não existir ou não corresponder aos dados disponíveis no início do projeto. Uma lista nominal de e-mails corporativos pode conter aliases, endereços SMTP secundários ou endereços que não representam o UPN primário dos usuários. Além disso, uma conta válida no Entra ID pode nunca ter tido o OneDrive provisionado, portanto a ausência de um site pessoal no OneDrive não comprova que a identidade não existe.

O Seamless SSO X9 valida identificadores candidatos pelo fluxo de autenticação da Microsoft, sem depender do padrão de URL ou do provisionamento do OneDrive. Isso o torna um caminho complementar quando a enumeração via OneDrive retorna resultados incompletos ou negativos: o operador pode transformar padrões nominais conhecidos em UPNs candidatos, testar esses candidatos diretamente e separar evidência de identidade de evidência de provisionamento do OneDrive.

As duas técnicas respondem a perguntas diferentes:

- A enumeração via OneDrive verifica se um artefato previsível de site pessoal está externamente observável.
- O Seamless SSO X9 verifica se o fluxo de autenticação da Microsoft reconhece o identificador candidato.

Nenhum dos sinais deve ser tratado isoladamente como absoluto. A correlação entre eles amplia a cobertura e ajuda a explicar falsos negativos causados por aliases, endereços não primários, diferenças de nomenclatura ou contas sem OneDrive provisionado.

## Aviso de autorização

Utilize esta ferramenta somente contra tenants e identidades explicitamente cobertos por uma autorização válida. A enumeração de usernames produz dados sensíveis do cliente e pode acionar alertas do provedor de identidade, logs de proxy ou controles de segurança da Microsoft.

## Funcionamento

Para cada UPN candidato, a ferramenta envia uma requisição para:

```text
https://login.microsoftonline.com/common/GetCredentialType
```

A resposta é mapeada para os seguintes estados:

| Estado | Significado | Comportamento no checkpoint |
| --- | --- | --- |
| `VALID` | A resposta atual indica que a conta existe. | Marcado como processado. |
| `INVALID` | A resposta atual indica que a conta não existe. | Marcado como processado. |
| `UNKNOWN` | O HTTP foi concluído, mas a resposta não foi conclusiva. | Preservado no histórico e tentado novamente em uma execução futura. |
| `ERROR` | Timeout, falha de proxy, erro de conexão ou resposta HTTP diferente de 200. | Preservado no histórico e tentado novamente em uma execução futura. |

O parser atual considera os valores `0`, `5` e `6` de `IfExistsResult` como válidos, `1` como inválido e qualquer outro valor como desconhecido.

## Funcionalidades

- Modos mutuamente exclusivos para lista de usernames e lista de e-mails completos.
- Delay, jitter, pausa de throttling e tentativas configuráveis.
- Validação canary antes do início da enumeração principal.
- Outputs TXT, CSV e JSON.
- Escrita incremental e atômica de checkpoint, estatísticas e JSON.
- Retomada sem classificar permanentemente erros de transporte como usuários inválidos.
- Rotação de proxy após uma quantidade configurável de respostas.
- Validação opcional de proxies por meio de `https://ifconfig.me`.
- User-Agent fixo ou rotação aleatória de User-Agents.
- Logging de debug para troubleshooting de requisições e respostas.

## Requisitos

- Python 3.10 ou superior.
- Acesso à Internet para os endpoints de login da Microsoft.
- Proxies HTTP autorizados, opcionalmente.

Todas as dependências de runtime e suas dependências transitivas estão fixadas em `requirements.txt`.

## Instalação

```bash
git clone https://github.com/SEU-USUARIO/SeamlessSSO-X9.git
cd SeamlessSSO-X9

python3 -m venv .venv
source .venv/bin/activate
python3 -m pip install --upgrade pip
python3 -m pip install -r requirements.txt

mkdir -p users outputs logs
```

Exiba a ajuda integrada:

```bash
python3 seamless_sso_x9.py --help
```

## Formatos de entrada

### Lista de usernames

Utilize `--user-list` com `--domain`. Cada linha não vazia deve conter somente a parte correspondente ao username:

```text
john.doe
jane.smith
svc.backup
```

O comando abaixo converte os valores em `john.doe@example.com`, `jane.smith@example.com` e `svc.backup@example.com`:

```bash
python3 seamless_sso_x9.py \
  --user-list ./users/usernames.txt \
  --domain example.com
```

### Lista de e-mails completos

Utilize `--mail-list` quando cada linha não vazia já contiver um UPN completo:

```text
john.doe@example.org
jane.smith@example.org
svc.backup@example.org
```

```bash
python3 seamless_sso_x9.py \
  --mail-list ./users/emails-to-check.txt
```

`--mail-list` e `--user-list` são mutuamente exclusivos. Exatamente um deles é obrigatório.

## Exemplos completos

Todos os domínios, nomes de arquivo e contas canary abaixo são fictícios. Substitua-os somente por dados cobertos pela autorização do projeto.

### Lista de usernames com domínio

```bash
python3 seamless_sso_x9.py \
  --user-list /opt/SeamlessSSO-X9/users/usernames.txt \
  --domain example.com \
  --sleep-time 20.0 \
  --jitter-percent 25 \
  --throttling-time 350 \
  --max-retries 3 \
  --retry-delay 15 \
  --canary-test "definitely-not-a-user-7f3c2a@example.com" \
  --output-file ./outputs/out.usernames_example.com.csv \
  --output-format csv \
  --checkpoint-file ./outputs/usernames_example.com.checkpoint \
  --stats-file ./logs/stats.usernames_example.com.json \
  --user-agent-file ./configs/user-agents.txt \
  --proxy-list ./configs/proxies/proxy-list.txt \
  --number-requests-per-ip 1 \
  --test-proxies
```

### Lista de e-mails completos

```bash
python3 seamless_sso_x9.py \
  --mail-list /opt/SeamlessSSO-X9/users/emails-to-check.txt \
  --sleep-time 15.0 \
  --jitter-percent 25 \
  --throttling-time 350 \
  --max-retries 3 \
  --retry-delay 10 \
  --canary-test "definitely-not-a-user-91bd4e@example.org" \
  --output-file ./outputs/out.emails_example.org.csv \
  --output-format csv \
  --checkpoint-file ./outputs/emails_example.org.checkpoint \
  --stats-file ./logs/stats.emails_example.org.json \
  --user-agent-file ./configs/user-agents.txt \
  --proxy-list ./configs/proxies/proxy-list.txt \
  --number-requests-per-ip 1 \
  --test-proxies
```

O arquivo de proxies do repositório contém endereços de documentação definidos pela RFC 5737. Eles são placeholders e não devem passar em `--test-proxies`. Substitua-os por endpoints autorizados antes de habilitar a validação de proxies.

## Referência completa da linha de comando

### Seleção de input

#### `--mail-list CAMINHO`

Lê endereços de e-mail ou UPNs completos, um por linha não vazia.

- Mutuamente exclusivo com `--user-list`.
- Não utiliza `--domain`.
- Obrigatório quando `--user-list` não é fornecido.

#### `--user-list CAMINHO`

Lê fragmentos de username, um por linha não vazia, e adiciona o valor fornecido em `--domain`.

- Mutuamente exclusivo com `--mail-list`.
- Requer `--domain`.
- Obrigatório quando `--mail-list` não é fornecido.

#### `--domain DOMÍNIO`

Domínio adicionado a cada valor carregado por `--user-list`.

- Obrigatório com `--user-list`.
- Aceita `example.com` ou `@example.com`.
- Ignorado no modo `--mail-list`.

### Temporização e throttling

#### `--sleep-time SEGUNDOS`

Delay base entre candidatos.

- Tipo: número de ponto flutuante.
- Padrão: `2.0` segundos.
- O jitter é calculado a partir desse valor.
- Utilize um valor não negativo.

#### `--jitter-percent PERCENTUAL`

Aplica uma variação aleatória positiva ou negativa sobre `--sleep-time`.

- Tipo: inteiro.
- Padrão: `0`.
- Faixa esperada: `0` a `100`.
- Exemplo: `--sleep-time 20 --jitter-percent 25` produz delays entre aproximadamente 15 e 25 segundos.
- Valores fora da faixa esperada não são recusados pelo CLI e não devem ser utilizados.

#### `--throttling-time SEGUNDOS`

Pausa aplicada quando a resposta contém `ThrottleStatus` diferente de zero.

- Tipo: inteiro.
- Padrão: `300` segundos.
- A ferramenta retoma automaticamente após a pausa.

### Comportamento de retry

#### `--max-retries QUANTIDADE`

Número total máximo de tentativas para um candidato quando as requisições falham ou continuam inconclusivas.

- Tipo: inteiro.
- Padrão: `3` tentativas.
- O valor representa tentativas totais, e não três retries depois de uma requisição inicial.
- Um resultado final `ERROR` ou `UNKNOWN` não é marcado como processado e pode ser testado novamente em outra execução.

#### `--retry-delay SEGUNDOS`

Delay fixo entre tentativas do mesmo candidato.

- Tipo: inteiro.
- Padrão: `8` segundos.
- Aplicado a erros de transporte, respostas diferentes de HTTP 200 e respostas HTTP 200 inconclusivas.

### Validação canary

#### `--canary-test EMAIL`

Testa uma conta reconhecidamente inexistente antes de processar a lista principal.

- O canary deve utilizar o mesmo domínio autorizado do tenant da lista alvo.
- Deve ser um username que comprovadamente não existe.
- A resposta esperada é `IfExistsResult=1`.
- Se o canary parecer válido ou retornar uma resposta inconclusiva, a ferramenta solicita confirmação antes de continuar.
- A omissão desta opção desabilita a verificação de confiabilidade inicial.

### Arquivos de output e retomada

#### `--output-file CAMINHO`

Destino dos resultados da enumeração.

- Padrão: `valid_users.txt`.
- O arquivo contém todos os estados, não somente usuários válidos.
- Conteúdo compatível existente é preservado e históricos ausentes do checkpoint são sincronizados.
- O caminho não pode colidir com inputs, checkpoint, stats, script ou `requirements.txt`.

#### `--output-format {txt,csv,json}`

Seleciona o formato de serialização utilizado em `--output-file`.

- Padrão: `txt`.
- `txt`: um resultado legível por linha.
- `csv`: colunas de e-mail, estado, `IfExistsResult`, status HTTP, proxy, mensagem e timestamp.
- `json`: contadores resumidos e histórico completo de resultados.
- O formato é controlado por esta opção, não pela extensão do nome do arquivo.

#### `--checkpoint-file CAMINHO`

Arquivo de estado JSON utilizado para retomar execuções interrompidas.

- Padrão: `enumeration.checkpoint`.
- Gravado de forma atômica depois de cada resultado registrado.
- Usuários definitivamente válidos e inválidos são ignorados na retomada.
- Entradas com erro ou desconhecidas continuam elegíveis para novas tentativas.
- Checkpoints legados são normalizados durante o carregamento.

#### `--stats-file CAMINHO`

Estatísticas de execução atualizadas continuamente.

- Padrão: `enumeration.stats`.
- O conteúdo é JSON independentemente da extensão do arquivo.
- Inclui contadores, velocidade de processamento, ETA, quantidade de throttles e erros consecutivos.
- Gravado atomicamente depois de cada candidato.

### Seleção de User-Agent

#### `--user-agent STRING`

Utiliza o User-Agent fornecido em todas as requisições.

- Se nenhuma opção de User-Agent for fornecida, a ferramenta utiliza o valor interno semelhante a Windows/Chrome.
- Se `--user-agent` e `--user-agent-file` forem fornecidos juntos, o valor fixo de `--user-agent` prevalece nas requisições.

#### `--user-agent-file CAMINHO`

Carrega um User-Agent por linha não vazia e seleciona um aleatoriamente para cada requisição.

- O repositório inclui `configs/user-agents.txt` como lista de exemplo.
- Um `--user-agent` fixo prevalece se as duas opções forem utilizadas.

### Tratamento de proxies

#### `--proxy-list CAMINHO`

Carrega uma URL de proxy por linha não vazia.

Formato esperado:

```text
http://IP:PORTA
```

- O mesmo proxy é enviado às configurações HTTP e HTTPS do `requests`.
- Sem esta opção, a ferramenta utiliza o comportamento de rede padrão do `requests`.
- A lista fornecida no repositório é um template de documentação não funcional.

#### `--number-requests-per-ip QUANTIDADE`

Quantidade de respostas HTTP concluídas antes da rotação para o próximo proxy.

- Tipo: inteiro.
- Padrão: `10`.
- Tem efeito somente quando `--proxy-list` é fornecido.
- O valor `1` rotaciona depois de cada resposta concluída.

#### `--test-proxies`

Valida todos os proxies configurados antes da enumeração.

- Desabilitado por padrão.
- Requer `--proxy-list` para ter efeito.
- Envia uma requisição por cada proxy para `https://ifconfig.me`.
- Encerra a execução se nenhum proxy passar na validação.

### Diagnóstico

#### `--debug`

Habilita logging em nível debug.

O debug pode incluir UPNs completos, payloads de requisição, headers e corpos de resposta, valores de User-Agent, URLs de proxy e detalhes de exceções. Trate a captura do terminal como evidência sensível do projeto.

#### `-h`, `--help`

Exibe a referência integrada do comando e encerra.

## Exemplos de output

### TXT

```text
john.doe@example.com | [VALID] | IfExistsResult=0 | HTTP=200 | Proxy=Direct
jane.smith@example.com | [INVALID] | IfExistsResult=1 | HTTP=200 | Proxy=Direct
svc.backup@example.com | [ERROR] | IfExistsResult=-1 | HTTP=503 | Proxy=Direct
```

### CSV

A coluna `valid` contém o estado do resultado: `VALID`, `INVALID`, `UNKNOWN` ou `ERROR`.

```csv
email,valid,if_exists_result,http_status,proxy_used,message,timestamp
john.doe@example.com,VALID,0,200,Direct,USUARIO VALIDO,2026-01-01T12:00:00
```

### JSON

O output JSON inclui contadores resumidos e um array `results`. Ele é regravado atomicamente após cada resultado para permanecer válido durante execuções interrompidas.

## Comportamento de retomada

Utilize o mesmo input, output, checkpoint e formato para continuar um trabalho interrompido:

```bash
python3 seamless_sso_x9.py \
  --mail-list ./users/emails-to-check.txt \
  --output-file ./outputs/results.json \
  --output-format json \
  --checkpoint-file ./outputs/results.checkpoint
```

A ferramenta carrega o checkpoint, remove da fila os UPNs definitivamente processados, sincroniza no output resultados ausentes e tenta novamente entradas anteriores com estado `ERROR` ou `UNKNOWN`.

## Observações operacionais

- Utilize um canary do mesmo domínio do tenant para medir um comportamento relevante para aquele tenant.
- Proxies públicos podem registrar destino, temporização e metadados de conexão. Utilize somente infraestrutura autorizada.
- `--test-proxies` acessa um serviço de terceiros antes da enumeração.
- Não publique listas de usernames, outputs, checkpoints, estatísticas ou logs de debug.
- Utilize arquivos de output e checkpoint separados para cada tenant e lote de input.
- O comportamento padrão das respostas da Microsoft não possui garantia de estabilidade.

