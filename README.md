# Sentinela

Monitor de sites e serviços com painel web. Avisa quando algo cai e quando
volta. Usa só a biblioteca padrão do Python, sem nada para instalar.

![Painel do Sentinela com quatro serviços simulados](docs/painel.png)

## Experimente

Precisa de Python 3.11 ou mais novo.

```sh
python -m sentinela demo
```

Abra <http://127.0.0.1:8080>. A demonstração cria serviços falsos no seu
computador, e um deles cai de tempos em tempos.

## Usar de verdade

Copie `config.exemplo.toml` para `config.toml` e liste seus serviços:

```toml
intervalo = 30
falhas_para_alerta = 3

[[servico]]
nome = "Meu site"
url = "https://example.com"
contem = "Example Domain"   # opcional: texto que deve aparecer na página

[[servico]]
nome = "Banco de dados"
tipo = "tcp"
host = "192.168.0.10"
porta = 5432
```

| Comando | O que faz |
|---|---|
| `python -m sentinela run` | monitora sem parar e abre o painel |
| `python -m sentinela check` | verifica tudo uma vez; sai com código 1 se algo falhar |
| `python -m sentinela demo` | painel com serviços simulados |

O `check` serve para scripts e pipelines:

```console
$ python -m sentinela check -c config.exemplo.toml
OK     Site               95 ms  HTTP 200
OK     API do GitHub     111 ms  HTTP 200
OK     DNS do Google      59 ms  porta aberta
```

### Avisos

Defina `SENTINELA_WEBHOOK` com o endereço de um webhook do Discord para receber
uma mensagem quando um serviço cair ou voltar. Outros sistemas funcionam se
aceitarem um POST com `{"content": "mensagem"}`.

## Como funciona

```
config.toml ──► monitor ──► checks    uma thread por serviço (HTTP ou TCP)
                   │
                   ├──► storage       histórico e incidentes em SQLite
                   ├──► webhook       aviso de queda e de volta
                   └──► web           painel + GET /api/status (JSON)
```

- **Falha isolada não é queda.** O serviço fica "instável" e só vira incidente
  depois de `falhas_para_alerta` falhas seguidas. O início registrado é o da
  primeira falha.
- **Reiniciar não repete avisos.** O incidente aberto fica no banco, então o
  Sentinela sabe que aquela queda já foi avisada.
- **p95 em vez de média.** Mostra a latência que 95% das respostas não
  ultrapassam; uma média esconderia os momentos lentos.

## Segurança

O painel não tem login e, por padrão, só aceita acessos do próprio computador.
Antes de usar `--host 0.0.0.0`, lembre que ele mostra os endereços monitorados
a qualquer pessoa da rede.

## Testes

```sh
python -m unittest
```

Os testes sobem servidores locais e não precisam de internet.

## Licença

[MIT](LICENSE)
