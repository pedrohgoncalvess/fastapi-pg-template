# Convenção de logging

O contrato segue os eventos de acesso do Orbia e o padrão de logging operacional
do Miner Control. Use `from log import get_logger` com um módulo estável e nomes de
evento constantes em inglês, em `snake_case`. Envie dados variáveis nos campos
permitidos em `extra`. Ao adicionar um campo, defina seu tipo, origem e limite
na captura central em `log/config.py`.

## Formato e correlação

- Emita um objeto JSON UTF-8 por linha física no stdout. Use o serializador
  central e mantenha o evento no nível raiz do JSON.
- Todo evento tem `timestamp` em UTC (RFC 3339, com `Z`), `schema_version: 1`,
  `project`, `service_name`, `source`, `module`, `level`, `event`,
  `correlation_id`, `user_id` e `organization_id`. Evolua mudanças incompatíveis
  com uma nova versão e migração dos consumidores.
- Configure identidades estáveis por implantação em `LOG_PROJECT` e
  `LOG_SERVICE_NAME`. Os padrões são `fastapi-template` e `fastapi-template-api`.
  `LOG_LEVEL` define o nível mínimo e usa `INFO` por padrão.
- Aceite um UUID válido de até 36 caracteres em `X-Correlation-ID` ou gere outro.
  Disponibilize o UUID em `request.state.correlation_id`, devolva-o no cabeçalho
  da resposta e propague-o em operações relacionadas. O contexto é local à
  requisição. Fora de uma operação correlacionada, cada evento recebe seu UUID.
- Use IDs públicos/opacos provenientes da autenticação verificada e do escopo de
  negócio conhecido. Neste template, `user_id` e `organization_id` ficam como
  `null` porque o modelo só tem ID sequencial de usuário e não tem organização.

## Acessos e erros

O observador ASGI em `log/http.py` registra um `http_request_completed` por
resposta observada, inclusive rejeições e respostas dos handlers de erro.
O evento contém `http_method` (métodos conhecidos ou `OTHER`), `http_route`
(template do framework ou `<unmatched>`), `status_code`, `duration_ms` e
`duration_scope: "response_headers"`. A duração usa relógio monotônico até
o início da resposta. Níveis: `INFO` abaixo de 400, `WARN` para 4xx e `ERROR`
para 5xx. Os logs nativos de acesso do Uvicorn e do Gunicorn são suprimidos no
processo da API para evitar duplicidade.

```json
{"timestamp":"2026-11-27T15:00:00.123Z","schema_version":1,"project":"fastapi-template","service_name":"fastapi-template-api","source":"api","module":"api.access","level":"INFO","event":"http_request_completed","correlation_id":"dcb775e2-a047-4f47-a48b-91322b0f0053","user_id":null,"organization_id":null,"http_method":"GET","http_route":"/openapi.json","status_code":200,"duration_ms":4.2,"duration_scope":"response_headers"}
```

- Rejeições esperadas são cobertas pelo acesso. Registre exceções inesperadas na
  camada que as trata. O observador emite `application_error` ou
  `http_stream_failed` após o início de uma resposta incompleta. Uma requisição
  cancelada antes dos cabeçalhos gera `http_request_aborted` sem status fictício.
- `service_started` e `service_stopped` marcam o ciclo da API.
  `database_healthcheck_failed` registra a falha absorvida pelo health check
  e `database_engine_disposed` registra o descarte concluído do engine.
  O rollback propaga a falha à camada que vai tratá-la.
- Para novos jobs e integrações, use eventos próprios como
  `job_completed`, `job_failed`, `integration_request_completed` e
  `integration_request_failed`. Registre sucesso depois do resultado confirmado
  e mantenha a duração de execução ou integração separada da duração HTTP.

## Dados e entrega

- Exclua senhas, tokens, cookies, emails, IPs, IDs internos, headers brutos,
  corpos, URLs de requisição, query strings, SQL e credenciais de conexão. A
  captura usa campos permitidos e não encaminha texto livre. Diagnósticos incluem
  tipo da exceção e até 24 frames com arquivo, função e linha, sem mensagem,
  caminhos absolutos, código-fonte ou variáveis locais.
- A fila por processo tem 2048 posições e descarta o evento novo quando cheia.
  Uma thread escreve e serializa. `logging_pipeline_degraded` reporta contadores
  cumulativos de descarte e falha de emissão quando mudam. O encerramento normal
  tenta drenar por até dois segundos. Saída bloqueada, saturação ou encerramento
  abrupto podem causar perda. O bootstrap do servidor externo, incluindo o
  processo master do Gunicorn, usa a configuração do próprio servidor.
- Substitui o formato em arquivo delimitado por `|`. Colete stdout via Alloy ou
  equivalente. Use labels estáveis de projeto, serviço ou ambiente no Loki, com
  `project` alinhado ao JSON. Mantenha rota, duração e IDs no corpo do evento.
  Auditoria durável precisa de armazenamento próprio.

# Convenção de commits e branches

- Use Conventional Commits no formato `tipo(escopo): descrição`. Escreva o
  escopo, a descrição e, se houver, o corpo e os rodapés em inglês. Use um
  escopo curto para a área alterada (`api`, `db`, `deps`) e comece a descrição
  com um verbo no imperativo.
- Use `feat` para funcionalidades, `fix` para correções, `chore` para
  manutenção e, conforme a mudança, `docs`, `refactor`, `perf`, `test`,
  `build`, `ci`, `style` ou `revert`.
- Exemplos de commits:
  - `feat(auth): add token refresh`
  - `fix(db): handle connection timeouts`
  - `chore(deps): update FastAPI`
- Nomeie branches de trabalho como `<tipo>/<descricao-em-ingles>`. Use os
  mesmos tipos dos commits e uma descrição curta em minúsculas, com palavras
  separadas por hífens. Exemplos: `feat/add-token-refresh`,
  `fix/handle-connection-timeouts` e `chore/update-dependencies`.
- O nome da branch deve descrever a mudança. Nunca inclua `codex` nem o nome
  de qualquer outro agente, seja como prefixo ou em qualquer parte do nome.
