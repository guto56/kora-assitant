"""Textos usados para gerar as vozes do treino da wake word "Kora".

POSITIVAS: jeitos de chamar a Kora.
PARECIDAS: palavras e trechos que soam perto de "Kora" e NÃO podem acordar.
FRASES: fala comum em português, para o modelo aprender o que é conversa normal.
COMANDOS: o que vem depois de "Kora" (para o modelo ver "Kora, que horas são" emendado).
"""
import random

# Grafias que fazem o sintetizador falar "Kóra" (o mais comum) e "Kôra".
GRAFIAS = ["Kóra"] * 6 + ["Córa"] * 3 + ["Kôra"] * 2 + ["Kora"] * 2
# Para vozes em inglês (sotaque diferente): "Cora" vira "Kór-a".
GRAFIAS_EN = ["Kora", "Cora", "Korra"]

CHAMADAS = ["{k}", "{k}", "{k}", "{k}.", "{k}?", "{k}!", "{k},", "ei {k}", "oi {k}", "ok {k}", "ô {k}", "ei, {k}"]
# "Kora" falado com um comando logo depois (a mesma voz fala os dois): entonação de quem vai continuar.
CHAMADAS_FRASE = ["{k},", "{k},", "{k},", "{k}", "ei {k},", "oi {k},", "ok {k},"]

PARECIDAS = [
    "agora", "hora", "horas", "cara", "cola", "Laura", "Clara", "Carla", "Dora", "Nora", "fora", "bora", "ora",
    "coral", "corra", "corre", "corpo", "corda", "gorda", "coro", "cura", "cor", "Coreia", "coroa", "cobra", "copa",
    "Coca", "Cuca", "cora-se", "aurora", "Lara", "Sara", "Mara", "Tora", "Torá", "Bora Bora", "Cora Coralina",
    "colar", "corar", "Kátia", "Karina", "Carol", "Corinthians", "corrida", "coragem", "caro", "Caio", "Cauã",
    "porra", "gola", "bola", "mola", "sola", "rola", "cova", "nova", "prova", "louca", "pouca", "toca", "boca",
    "foca", "roca", "Cláudia", "Gloria", "Flora", "Dolores", "Lorena", "coruja", "corredor", "goiaba", "cuíca",
    "Cora", "korean", "core", "Kauã", "Ko", "ra", "Ka", "Kó", "Korinho",
    "agora sim", "agora não", "que hora", "que horas", "uma hora", "cara legal", "olha a hora", "vamos embora",
    "embora", "senhora", "demora", "melhora", "chora", "namora", "explora", "decora", "devora", "colabora",
    "sabe a hora", "a cara dela", "toca aí", "calma", "carga", "corta", "porta", "volta", "conta", "costa",
    "coração", "Korea", "o cara", "a gola", "cobra", "Kombi", "Coca-Cola", "Corá", "colorau",
]
# "Cora" aparece acima porque o sintetizador, sem acento, às vezes fala "Côra" fechado e curto.
# Essa linha sai das negativas: soa igual a "Kora" e confundiria o modelo.
PARECIDAS = [p for p in PARECIDAS if p.lower() not in {"cora"}]

PARECIDAS_FRASE = [
    "{w}", "{w}", "{w}", "{w}?", "{w}!", "é {w}", "a {w}", "ei {w}", "oi {w}", "ok {w}", "{w} mesmo", "olha {w}",
]

COMANDOS = [
    "que horas são", "acende a luz", "apaga a luz da sala", "toca uma música", "qual a previsão do tempo",
    "liga o ventilador", "para", "aumenta o volume", "me lembra de tomar água", "quanto é dois mais dois",
    "conta uma piada", "desliga a TV", "abre a cortina", "como está o trânsito", "põe um timer de cinco minutos",
    "qual é a capital da França", "boa noite", "bom dia", "tudo bem com você", "manda uma mensagem pra minha mãe",
]

FRASES = [
    "bom dia, tudo bem com você", "agora eu vou sair pra trabalhar", "que horas são agora", "você viu a minha chave",
    "a gente precisa comprar pão", "hoje o dia está muito quente", "cara, que calor que está fazendo",
    "eu vou tomar um banho e já volto", "a Laura ligou pra você", "olha a hora, vamos atrasar", "onde está o carregador",
    "a comida já está pronta", "liga a televisão no jornal", "eu não sei o que fazer agora", "amanhã tem prova na faculdade",
    "vamos jantar fora hoje", "fecha a porta, por favor", "o cachorro está latindo de novo", "eu acho que vai chover",
    "esse filme é muito bom", "manda mensagem quando chegar", "a Clara vem almoçar aqui no domingo", "tá muito caro isso",
    "a conta de luz veio alta", "pega um copo de água pra mim", "eu vou dormir cedo hoje", "quem ganhou o jogo ontem",
    "o Corinthians jogou mal", "a aula começa às sete horas", "eu esqueci o celular no carro", "abre a janela da sala",
    "a internet caiu de novo", "você vai na festa sábado", "eu comprei uma camisa nova", "o mercado fecha que horas",
    "que cara legal ele é", "a gente se fala mais tarde", "eu preciso estudar python hoje", "o trânsito estava horrível",
    "ela chora toda vez que vê esse filme", "a senhora quer um café", "isso demora muito", "a Dora mora aqui perto",
    "eu vou embora agora", "a Nora ligou de novo", "a cor da parede ficou bonita", "o coral da igreja cantou bem",
    "corre que o ônibus está saindo", "meu corpo está doendo", "a corda arrebentou", "essa cobra é venenosa",
    "a copa do mundo começa logo", "ele foi pra Coreia", "a coroa da rainha", "o coro cantou alto",
    "o médico disse que tem cura", "a aurora estava linda", "vamos pra Bora Bora nas férias", "eu li a Cora Coralina",
    "a cola não grudou", "olha o que ela fez", "pode desligar o ar", "liga pra pizzaria", "o pão de queijo acabou",
    "você está me ouvindo", "a música está muito alta", "abaixa o som um pouco", "eu não entendi nada",
    "fala mais devagar", "o professor passou trabalho", "vou na academia amanhã cedo", "o carro precisa de óleo",
    "a gasolina subiu de novo", "o aluguel vence dia dez", "minha mãe faz aniversário", "a Ana chegou",
    "vamos jogar videogame", "o computador travou", "reinicia o roteador", "o código não compila",
    "o servidor caiu de madrugada", "eu vou fazer um café", "o bolo ficou ótimo", "a geladeira está vazia",
    "compra leite e ovo", "a água acabou", "o gato subiu no telhado", "o vizinho está fazendo barulho",
    "está tocando a campainha", "abre o portão pra mim", "o entregador chegou", "eu pedi comida",
    "o jogo começa às nove", "a reunião foi cancelada", "o chefe pediu o relatório", "manda o arquivo por e-mail",
    "a impressora não funciona", "o mouse está sem pilha", "eu vou viajar em janeiro", "o voo atrasou",
    "a mala está pesada", "o hotel era bom", "a praia estava cheia", "faz frio de manhã", "o sol está forte",
    "choveu a noite inteira", "a rua alagou", "a energia caiu", "acende a vela", "cadê a lanterna",
    "o filme começa agora", "pausa o vídeo", "volta um pouco", "pula essa parte", "essa série é boa",
    "eu gosto de rock", "toca a guitarra", "afina o violão", "a corda do violão quebrou", "o show foi incrível",
    "o ingresso é caro", "a fila estava enorme", "eu não aguento mais", "que saudade de você", "me liga depois",
    "tchau, até amanhã", "boa noite, durma bem", "acorda que já está tarde", "o despertador tocou", "mais cinco minutos",
    "eu estou atrasado", "corre senão perde", "calma que dá tempo", "a escola fica longe", "pega o ônibus",
    "o metrô está lotado", "chama um carro", "quanto deu a corrida", "o motorista é legal", "a porta do carro",
    "a hora do almoço", "ela é uma senhora muito educada", "agora sim ficou bom", "agora não dá", "de hora em hora",
    "caramba, que susto", "nossa senhora", "credo, que coisa", "olha só que bonito", "presta atenção",
    "a Carla e a Clara são irmãs", "o Caio é meu primo", "a Karina mudou de casa", "o Carlos trabalha comigo",
    "a Glória fez aniversário", "a Flora gosta de flores", "a Lorena estuda medicina", "a Sara viajou",
    "isso é coisa de louco", "que bola fora", "a bola furou", "a boca está seca", "a foca nada bem",
    "vamos colaborar", "ele decora tudo", "o cachorro devora a ração", "ela namora faz tempo", "isso melhora com o tempo",
]

SUJEITOS = ["eu", "a gente", "você", "ele", "ela", "meu pai", "minha mãe", "o Augusto", "a Ana", "o pessoal", "o vizinho",
            "a professora", "meu irmão", "a Laura", "o Carlos", "a Clara", "o Caio", "a senhora"]
VERBOS = ["vai", "quer", "precisa", "gosta de", "acabou de", "esqueceu de", "vai tentar", "não pode", "resolveu", "sempre quis"]
ACOES = ["comprar um carro", "estudar para a prova", "arrumar a casa", "fazer o almoço", "sair mais cedo", "ligar pra mim",
         "ver o jogo", "consertar a pia", "trocar o pneu", "pagar a conta", "ir no mercado", "tomar um café",
         "dormir um pouco", "ler um livro", "jogar bola", "lavar a louça", "fazer exercício", "mudar de emprego",
         "aprender inglês", "assistir um filme", "visitar a avó", "plantar uma árvore", "pintar a parede", "chegar agora"]
FECHOS = ["", "", "hoje", "amanhã", "agora", "depois", "mais tarde", "na semana que vem", "de manhã", "à noite",
          "daqui a uma hora", "ontem", "toda hora", "cara", "se der"]


def frases_geradas(n: int, rng: random.Random) -> list[str]:
    """Frases do dia a dia montadas de pedaços, para ter mais variedade de fala."""
    out = []
    for _ in range(n):
        f = f"{rng.choice(SUJEITOS)} {rng.choice(VERBOS)} {rng.choice(ACOES)} {rng.choice(FECHOS)}".strip()
        out.append(f)
    return out
