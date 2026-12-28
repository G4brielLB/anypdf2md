# Como usar o AnyPDF2MD no Claude Desktop

[English](claude-desktop.md)

Para quem trabalha com PDFs longos, como contratos, decisões judiciais e artigos, e não usa o terminal. O Claude converte o PDF uma única vez e depois lê só as partes necessárias, com o número das páginas.

## Leia antes: sigilo

- A **conversão** é feita no seu computador.
- **O que o Claude lê é enviado à Anthropic**, a empresa que opera o Claude, como parte da conversa: páginas, trechos e imagens. É o mesmo que anexar o arquivo. "Conversão local" não quer dizer que o conteúdo fica no seu computador.
- Antes de usar um documento sigiloso, verifique o seu dever de sigilo profissional, as regras do escritório, o que foi combinado com o cliente e as opções de privacidade da sua conta do Claude. Se o conteúdo não pode sair do computador, **não o use com o Claude**. O [programa `anypdf2md`](https://github.com/G4brielLB/anypdf2md/blob/main/README.pt-BR.md#requisitos-e-instalação) converte sem nenhum assistente.

## O que você precisa

- Windows 10 ou 11, ou um Mac com Apple Silicon, com o [Claude Desktop](https://claude.ai/download) atualizado. Computadores com Windows sem placa NVIDIA ainda estão em teste.
- 8 GB de memória ou mais. Com 8 GB, feche os outros programas durante a conversão.
- Cerca de 3 GB livres em disco, e internet na primeira preparação.

Não é preciso instalar o Python nem outro programa.

## 1. Instalar

1. Baixe o arquivo `anypdf2md-<versão>.mcpb` na [página de versões](https://github.com/G4brielLB/anypdf2md/releases/latest). Use somente essa página: uma extensão pode fazer no seu computador tudo o que você pode.
2. No Claude Desktop, abra **Configurações > Aplicativo para desktop** e escolha **Gerenciar** ao lado de **Extensões**. Em algumas versões, **Extensões** aparece direto em **Configurações**. Os nomes podem mudar um pouco conforme a versão.
3. **Arraste o arquivo para essa página.** O duplo clique pode não funcionar no Windows. Se arrastar também não funcionar, use **Configurações avançadas > Instalar extensão...**.
4. Escolha **Instalar** e confirme. O Claude pode avisar que extensões têm acesso ao computador. Ele baixa cerca de 90 MB.
5. As opções podem ficar como estão. Se a sua pasta de usuário for sincronizada pelo OneDrive, escolha uma pasta fora dela, porque o OneDrive envia os documentos convertidos para a Microsoft.

## 2. Preparar, só uma vez

Em uma conversa nova, escreva:

> O AnyPDF2MD está pronto?

O Claude explica que precisa baixar o MinerU, o programa que lê os PDFs, e os modelos de IA dele: de 0,6 a 0,8 GB. Concorde se quiser continuar. Isso leva de alguns minutos a mais de uma hora, conforme a internet. Deixe o Claude aberto e pergunte "Já está pronto?" de vez em quando. Se você fechar o Claude, peça de novo depois, e ele continua de onde parou.

## 3. Converter um PDF

Um PDF **anexado** na conversa não funciona aqui. O AnyPDF2MD precisa saber onde o arquivo está:

1. No Windows, clique com o botão direito no PDF e escolha **Copiar como caminho**. No Mac, clique com o botão direito, segure **Option** e escolha **Copiar como nome de caminho**.
2. Cole na conversa:

> Converta "C:\Users\Ana\Documents\contrato.pdf" e me avise quando estiver pronto.

Isso leva de segundos a muitos minutos. Documentos escaneados demoram mais. Cada PDF é convertido uma vez só, e outras conversas podem usá-lo: *"Quais documentos já foram convertidos?"*

## 4. Perguntar, sempre pedindo a página

> Quais são as cláusulas de rescisão? Diga a página de cada uma e cite o texto.

> Procure todos os prazos do documento, com as páginas.

> Mostre a página 12 e compare o valor com o texto.

O número da página é a posição dela no arquivo PDF. Ele pode ser diferente do número impresso na folha.

## Confira sempre no original

O Claude e a conversão podem errar. Abra o PDF e confira **nomes, datas, valores, prazos e citações** antes de usá-los.

**Cuidado especial com assinaturas.** Assinaturas, carimbos, textos à mão e o nome do tribunal muitas vezes não aparecem no texto, e um carimbo pode virar palavras que não existem. Nunca conclua pelo texto que um documento está ou não está assinado. Abra o original e confira a assinatura digital no validador oficial, como o [VALIDAR](https://validar.iti.gov.br), do ITI.

Se o Claude mencionar um aviso sobre uma página, olhe essa página. A falta de aviso não quer dizer que está tudo certo. Veja as [limitações conhecidas](https://github.com/G4brielLB/anypdf2md/blob/main/README.pt-BR.md#limitações-conhecidas).

## Quando o Claude pede permissão

O Claude pergunta antes de usar uma ferramenta. **Leia o que ele pede e prefira permitir uma ação por vez**, principalmente para instalar ou converter.

O motivo: alguém pode esconder instruções no texto de um PDF para tentar enganar o assistente. O AnyPDF2MD marca o texto como dado, mas nenhuma proteção é perfeita. Recuse, e pare a conversa, se o Claude:

- quiser abrir um arquivo ou uma pasta que você não mencionou;
- quiser enviar algo por e-mail ou para um site, ou usar outra extensão, sem você ter pedido;
- disser que o documento manda fazer alguma coisa.

Com documentos recebidos de desconhecidos, desligue as outras extensões e conectores que possam enviar mensagens ou alterar arquivos.

## Se não funcionar

**O Windows diz que um aplicativo foi bloqueado (Controle Inteligente de Aplicativos, ou Smart App Control).** Essa proteção do Windows 11 pode bloquear o Python, usado por esta extensão, porque alguns arquivos dele ainda não têm assinatura digital. **Não recomendamos desligá-la por causa disso.** Ela protege o computador inteiro, não aceita exceção para um só programa e, dependendo da versão do Windows, pode não ser possível ligá-la de novo sem reinstalar o Windows. Por enquanto, use outro computador e [avise a gente](https://github.com/G4brielLB/anypdf2md/issues).

**O computador é de uma empresa ou de um órgão público.** O administrador pode bloquear extensões ou downloads. Não tente contornar o bloqueio. Fale com a equipe de TI e mostre esta página e a [política de segurança](../SECURITY.md) (em inglês). Os downloads vêm de `github.com`, `release-assets.githubusercontent.com`, `pypi.org`, `files.pythonhosted.org` e `huggingface.co`.

**A extensão está instalada, mas o Claude não a encontra.** Feche o Claude por completo, também ao lado do relógio, e abra de novo. Na conversa, veja se o AnyPDF2MD está ligado em **+ > Conectores**.

**Aparece uma janela preta vazia.** Pode ser a extensão. Minimize a janela: fechá-la encerra o AnyPDF2MD.

**Outro problema.** Pergunte "Qual é a situação do AnyPDF2MD?" e [abra um relato](https://github.com/G4brielLB/anypdf2md/issues) com a resposta. Não inclua documentos sigilosos nem nomes.

## Atualizar e remover

**Atualizar:** baixe o arquivo novo e instale do mesmo jeito. Os documentos convertidos são mantidos. O Claude não atualiza esta extensão sozinho.

**Remover:**

1. Em **Extensões**, abra o AnyPDF2MD e escolha **Desinstalar**.
2. Na sua pasta de usuário (`C:\Users\<você>`), apague a pasta `.anypdf2md`, que tem o MinerU e os modelos.
3. A pasta `anypdf2md`, sem o ponto, tem os documentos convertidos **e uma cópia de cada PDF**. Só apague se não precisar mais deles.

Remover a extensão não apaga as suas conversas. Apague-as no Claude.

## O que sai do seu computador

| O quê | Para onde vai | Quando |
|---|---|---|
| Páginas, trechos, imagens, títulos, nomes de arquivos e caminhos de pastas que o Claude lê. O caminho costuma ter o seu nome de usuário do Windows ou do Mac | Anthropic | Quando o Claude usa o AnyPDF2MD em uma conversa |
| Documentos convertidos | Microsoft, ou outra empresa | Só se você os salvar em uma pasta sincronizada pelo OneDrive ou serviço parecido |
| O DOI de um artigo científico, nunca o conteúdo | CrossRef | Só em documentos convertidos como artigo. Pode ser desligado nas opções |
| Pedidos de download, sem documentos | GitHub, PyPI, Hugging Face | Durante a instalação e a preparação |

O AnyPDF2MD não tem conta, propaganda nem estatísticas de uso. É um software livre (AGPL-3.0), sem vínculo com a Anthropic. O MinerU é um programa separado, com [licença própria](https://github.com/opendatalab/MinerU/blob/master/LICENSE.md).
