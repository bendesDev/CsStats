# Fragboard

**Estatísticas detalhadas para o seu servidor de Counter-Strike: Source.** O Fragboard lê o log
do servidor, ao vivo por UDP ou importando os `.log`, e monta um painel web com ranking, prêmios,
duelos, duplas, armas, mapas, economia e uma página completa para cada jogador.

Feito para grupos de amigos, servidores de LAN e comunidades pequenas: um único processo Python,
sem dependências, sem banco externo e sem precisar de conta em lugar nenhum.

> 🇺🇸 *Self-hosted stats dashboard for Counter-Strike: Source servers. Reads the server log (live via
> UDP `logaddress_add` or by importing `.log` files) into SQLite and serves a web dashboard with
> per-player pages. Pure Python standard library, no dependencies. UI currently in Brazilian Portuguese.*

![Visão geral](docs/visao-geral.png)

<details><summary>Mais telas</summary>

![Página do jogador](docs/jogador.png)
![Confronto direto](docs/duelos.png)

</details>

## Destaques

- **Ao vivo ou por arquivo:** receba o log por UDP durante a partida ou só arraste o `.log` para o painel depois.
- **Nota no estilo HLTV 1.0**, ADR, % de headshot, sobrevivência, kills por rodada.
- **Duelos de abertura, trocas** (vingar um companheiro em até 5 s), **multi-kills e clutches** (1v1 a 1v5).
- **Confronto direto** em matriz, maiores rivalidades e taxa de vitória de cada dupla.
- **Página do jogador**:
  - comparação com a média do grupo;
  - pontos fortes e pontos a melhorar;
  - K/D por dia;
  - desempenho como CT e como TR, por mapa e por arma;
  - rivais, companheiros e compras.
- **Prêmios automáticos**: Matador, Cabeça de ouro, Sangue frio, Abre-alas, Ímã de bala…
- **Economia**: vitória por tipo de compra (eco, forçado, completo) e "zebras".
- Filtros por período, dia e mapa, guardados na URL para compartilhar um link já filtrado.
- Tema claro e escuro, funciona no celular.

## Começando

Precisa de Python 3.8 ou mais novo. Não há nada para instalar.

```bash
git clone https://github.com/bendesDev/CsStats.git fragboard
cd fragboard

# opcional: gera partidas de exemplo para ver o painel cheio
python3 demo.py
python3 collector.py --import demo_logs/*.log

python3 collector.py          # painel em http://localhost:8080, escutando log UDP na 27500
```

Para ver o modo ao vivo sem servidor, deixe o coletor rodando e simule uma partida:

```bash
python3 demo.py --udp 127.0.0.1:27500 --velocidade 20
```

Antes de usar com dados reais, apague `fragboard.db*` para descartar os exemplos.

## Duas formas de alimentar o painel

**1. Enviando o log (mais simples, não mexe no servidor).** Depois da partida, pegue o arquivo
em `cstrike/logs/` e arraste para qualquer página do painel, ou clique em **⬆ Enviar log**. Dá para
mandar vários de uma vez. Reenviar o mesmo arquivo não duplica nada. Se não for usar o modo ao vivo,
rode com `python3 collector.py --no-udp`.

Pela linha de comando também funciona:

```bash
python3 collector.py --import cstrike/logs/*.log                                      # direto no banco
curl --data-binary @L1124000.log -H "X-Filename: L1124000.log" http://localhost:8080/api/upload   # pela API
```

**2. Ao vivo por UDP.** O servidor manda cada linha do log para o Fragboard na hora, e o painel
se atualiza sozinho durante a partida. Veja a configuração abaixo.

As duas formas convivem: se o coletor caiu no meio da partida, envie o `.log` depois para completar.

## Configurando o servidor

No `cstrike/cfg/server.cfg`:

```
log on
mp_logdetail 3                       // registra dano ("attacked"), necessário para o ADR
mp_logfile 1                         // mantém os .log em cstrike/logs (útil para reimportar)
logaddress_add 192.168.0.10:27500    // IP da máquina onde roda o Fragboard
```

Libere a porta **UDP 27500** no firewall da máquina do Fragboard.

**Headshot e MVP** não fazem parte do log padrão do CS:S. Eles vêm do plugin
**SuperLogs: CS:S** (disponível no fórum da AlliedModders) (Metamod:Source + SourceMod).
Sem o plugin, o painel funciona e esconde essas colunas. O rodapé avisa quais dados faltam.

Se o Fragboard ficar fora do ar durante uma partida, envie depois o log do servidor pelo painel.
Linhas que já entraram por UDP são ignoradas, então nada é contado duas vezes.

## Opções

| Opção | Padrão | Descrição |
|---|---|---|
| `--titulo "Meu Servidor"` | `Fragboard` | nome exibido no topo do painel |
| `--udp host:porta` | `0.0.0.0:27500` | onde escutar o log |
| `--http host:porta` | `0.0.0.0:8080` | onde servir o painel |
| `--db arquivo` | `fragboard.db` | banco SQLite |
| `--min-rodadas N` | `10` | rodadas mínimas para entrar em rankings, médias e prêmios |
| `--import LOG...` | | importa arquivos e sai |
| `--raw arquivo` | | grava cada linha recebida (útil para depurar) |
| `--secret X` | | se o servidor usa `sv_logsecret` |
| `--no-udp` | | não escuta UDP (só envio/importação de log) |
| `--sem-upload` | | desativa o envio de log pelo painel |

> **Segurança:** o painel não tem login. Qualquer pessoa que acessa a página pode enviar um log e
> mexer nas estatísticas. Em rede local isso costuma bastar. Se for expor na internet, use
> `--sem-upload` ou coloque o painel atrás de um proxy com autenticação.

### Rodando como serviço (systemd)

```ini
# /etc/systemd/system/fragboard.service
[Unit]
Description=Fragboard
After=network-online.target

[Service]
WorkingDirectory=/opt/fragboard
ExecStart=/usr/bin/python3 collector.py --titulo "Meu Servidor"
Restart=on-failure
User=fragboard

[Install]
WantedBy=multi-user.target
```

## Como funciona

```
servidor CS:S ──UDP──▶ collector.py ──▶ SQLite (WAL) ◀── stats.py ◀── painel web (http.server)
     .log ──────────────▲ --import
```

| Arquivo | Papel |
|---|---|
| `collector.py` | listener UDP, importador, parser do log, banco e rotas HTTP |
| `stats.py` | todos os cálculos, feitos na leitura (mudar uma fórmula não exige reimportar) |
| `demo.py` | gerador de partidas falsas no formato real do log |
| `web/` | `dashboard.html`, `jogador.html`, `style.css`, `common.js` (JS puro) |

API JSON: `/api/meta`, `/api/summary?period=&map=`, `/api/player?id=&period=&map=`, `/api/debug`
(linhas do log que o parser não reconheceu) e `POST /api/upload` (corpo = conteúdo do `.log`,
nome no cabeçalho `X-Filename`, até 100 MB). `period` aceita `all`, `today`, `7d`, `30d`, `90d`
ou uma data `AAAA-MM-DD`.

### Definições

- **Nota**: `(KPR/0,679 + 0,7·sobrevivência/0,317 + multi-kills/1,277) / 2,7`, a fórmula HLTV 1.0. 1,00 é a média.
- **ADR**: dano em inimigos por rodada, limitado à vida que a vítima ainda tinha.
- **Abertura**: primeira kill da rodada. Por mapa, mostra a taxa de conversão em vitória.
- **Troca**: matar, em até 5 s, quem acabou de matar um companheiro.
- **Clutch**: último vivo do time contra 1 ou mais adversários. Conta como vencido se o time ganhou a rodada.
- **Economia**: gasto médio do time na rodada. Eco fica abaixo de $1.000, forçado abaixo de $2.500, completo acima disso, e a 1ª rodada é pistola.

## Identidade dos jogadores

Os jogadores são identificados pelo SteamID. Em servidores com `sv_lan 1`, todos aparecem como
`STEAM_ID_LAN`, e o Fragboard passa a usar o **nick** como identidade. Nesse caso, peça para o
pessoal manter o mesmo nome. Bots ficam ocultos por padrão (há um filtro quando existem).

## Limitações

- Testado com logs simulados no formato do Source. **Relatos e amostras de logs reais são muito bem-vindos.**
  Se algo não for reconhecido, rode com `--raw raw.log`, veja `/api/debug` e abra uma issue.
- O log só registra compras, então quem guarda a arma da rodada anterior aparece como gasto baixo na análise de economia.
- Interface só em português por enquanto.

## Contribuindo

Issues e pull requests são bem-vindos. Algumas ideias:

- tradução da interface (i18n);
- suporte a CS 1.6 / CS:GO (o formato do log é parecido);
- mesclar apelidos de um mesmo jogador;
- exportar CSV.

Antes de abrir um PR, teste com `python3 demo.py && python3 collector.py --db teste.db --import demo_logs/*.log`.

## Licença

[MIT](LICENSE)
