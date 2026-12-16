Nexus Adaptive Intelligence Engine (NAIE)
Technical Specification — Intelligent Model Routing & Reasoning Control
Propriedade	Definição
Produto	Nexus Platform
Módulo	Adaptive Intelligence Engine
Versão	1.0.0 — Draft
Público	Backend, Frontend e AI Engineering
Arquitetura	Provider-agnostic
Classificação	Local, CPU-only
Dependência de GPU	Nenhuma para o classificador
Dependência do LiteLLM	Não obrigatória
Status	Proposed for implementation

1. Executive Summary
Implementar um mecanismo centralizado de seleção inteligente de modelos de linguagem no Nexus Platform, capaz de analisar automaticamente a complexidade de uma solicitação, identificar os requisitos técnicos da tarefa e selecionar o modelo mais adequado entre os provedores disponíveis.

O mecanismo deverá minimizar custos operacionais sem comprometer a qualidade mínima necessária para a execução das tarefas, permitindo que o usuário controle explicitamente as preferências de roteamento, modelo e esforço de raciocínio.

A solução deverá aproveitar a infraestrutura multi-provider existente no Nexus, sem exigir alterações fundamentais na arquitetura dos agentes.
1.1. Objetivos
- Reduzir o custo médio por requisição.
- Selecionar modelos automaticamente com base na complexidade e nos requisitos da tarefa.
- Utilizar um classificador leve, executado exclusivamente em CPU.
- Permitir overrides por usuário, agente, conversa e mensagem.
- Normalizar os diferentes mecanismos de reasoning dos provedores.
- Preservar a continuidade durante conversas e execuções de agentes.
- Implementar fallback e escalonamento controlados.
- Garantir que restrições de privacidade e orçamento sejam respeitadas.
- Registrar métricas que permitam evolução futura para roteamento adaptativo.
1.2. Princípios arquiteturais
O agente não deve depender de um modelo específico. O modelo é um recurso de execução selecionado em runtime.

O classificador não deve executar a tarefa do usuário. Sua responsabilidade é fornecer informações para a decisão de roteamento.

O roteador deve ser determinístico sempre que possível, utilizando inferência adicional somente quando necessário.

O sistema deverá separar explicitamente:
Componente	Responsabilidade
Agent	Persona, conhecimento, ferramentas e instruções
Classifier	Estimativa de complexidade
Policy Engine	Preferências e restrições
Model Selector	Seleção do modelo elegível
Reasoning Resolver	Determinação do esforço de raciocínio
Provider Adapter	Comunicação com o provedor
Telemetry Engine	Métricas, custos e resultados

2. Functional Requirements
2.1. Model Selection
O Nexus deverá suportar dois modos de seleção de modelos.
Mode	Description
auto	O Nexus seleciona automaticamente o modelo mais adequado.
manual	O usuário seleciona explicitamente um modelo cadastrado.

No modo automático, todos os modelos habilitados para roteamento deverão ser considerados, independentemente do provedor.

No modo manual, o classificador não deverá interferir na seleção do modelo. Entretanto, as validações de segurança, compatibilidade, contexto, orçamento e reasoning continuam obrigatórias.

O sistema não deverá substituir silenciosamente um modelo selecionado manualmente. Fallback para outro modelo deverá depender de uma configuração explícita.
2.2. Routing Policies
O sistema deverá disponibilizar cinco políticas de roteamento.
Policy	Identifier	Description
Automatic	auto	Dynamically determine the best routing strategy.
Economy	economy	Minimize cost while maintaining acceptable quality.
Balanced	balanced	Balance quality, cost and latency.
Performance	performance	Prioritize quality and model capabilities.
Local only	local_only	Restrict inference to approved local infrastructure.

Automatic
O sistema determina dinamicamente a estratégia considerando a complexidade da tarefa, o tipo de agente, os requisitos técnicos, a continuidade da sessão, o orçamento disponível e a disponibilidade dos modelos.

O modo Automatic poderá resolver internamente para Economy, Balanced ou Performance.

Não deverá resolver automaticamente para uma política que viole restrições de privacidade ou orçamento.
Economy
Seleciona o modelo com menor custo estimado entre aqueles capazes de executar a tarefa com qualidade aceitável.

Deverá considerar o custo total esperado da execução, incluindo tokens de reasoning, retries e possíveis escalonamentos.

Não deverá selecionar um modelo inadequado simplesmente por ser gratuito.
Balanced
Equilibra qualidade, custo, latência e confiabilidade.

Deverá ser utilizado como política de fallback quando o modo Automatic não possuir informações suficientes para determinar uma estratégia específica.
Performance
Prioriza a capacidade do modelo para o domínio da tarefa.

Não significa necessariamente selecionar o modelo mais caro ou utilizar o máximo de reasoning.
Local only
Deverá ser implementado como uma restrição obrigatória de infraestrutura, e não apenas como um peso no algoritmo de ranking.

Quando ativado:
- Nenhuma inferência poderá ser enviada a provedores externos.
- Classificação, sumarização de contexto e avaliação de qualidade deverão ocorrer localmente.
- Fallback para cloud deverá ser proibido.
- Caso nenhum modelo local seja elegível, retornar um erro explícito.
- Serviços remotos privados somente poderão ser considerados locais se estiverem cadastrados dentro de uma zona de confiança aprovada.
A política não implica automaticamente que ferramentas externas, como pesquisa web, estejam bloqueadas. Para privacidade completa, deverá existir uma política adicional de acesso a ferramentas externas.

3. Universal Reasoning Control
3.1. Reasoning Levels
O Nexus deverá disponibilizar uma abstração universal de reasoning.
Level	Identifier	Description
Automatic	auto	Automatically determine reasoning effort.
Off	off	Disable explicit reasoning when supported.
Low	low	Minimal reasoning effort.
Medium	medium	Moderate reasoning effort.
High	high	Extended reasoning effort.
Maximum	max	Highest supported reasoning effort.

Reasoning deverá ser independente da política de roteamento e da seleção de modelos.
export type ReasoningLevel =
  | "auto"
  | "off"
  | "low"
  | "medium"
  | "high"
  | "max";


3.2. Provider Normalization
Cada provider adapter deverá implementar a tradução entre o nível universal do Nexus e os parâmetros nativos do modelo.
Provider	Possible mechanism
OpenAI	Reasoning effort
Anthropic	Thinking configuration / effort
Google Gemini	Thinking level / budget
DeepSeek	Thinking mode
Qwen	Thinking mode / budget
OpenRouter	Reasoning configuration
Ollama	Think parameter
MLX	Model-specific parameters and templates
Custom OpenAI-compatible	Capability-based mapping

Os mecanismos acima representam famílias de parâmetros. A implementação deverá verificar o suporte específico de cada modelo e versão da API.
3.3. Provider Adapter Interface
interface ReasoningAdapter {
  getSupportedLevels(
    model: ModelDefinition
  ): ReasoningLevel[];

  resolveReasoning(
    model: ModelDefinition,
    requested: ReasoningLevel
  ): ReasoningResolution;
}

interface ReasoningResolution {
  requestedLevel: ReasoningLevel;
  effectiveLevel: ReasoningLevel;
  providerParameters: Record<string, unknown>;
  supported: boolean;
  adjusted: boolean;
  adjustmentReason?: string;
}


3.4. Unsupported Reasoning Levels
O comportamento deverá ser configurável.
type UnsupportedReasoningBehavior =
  | "reject"
  | "nearest_supported"
  | "select_alternative_model";


Situation	Expected behavior
Auto model + unsupported reasoning	Selecionar outro modelo elegível.
Manual model + unsupported reasoning	Informar incompatibilidade ou solicitar ajuste.
Automatic reasoning	Utilizar o nível mais apropriado suportado.
Explicit reasoning off	Não selecionar modelos que obrigatoriamente utilizam thinking, salvo autorização explícita.
Explicit reasoning max	Utilizar o máximo suportado pelo modelo, respeitando orçamento.

O sistema deverá registrar tanto o reasoning solicitado quanto o efetivamente utilizado.

Não deverá simular suporte a reasoning simplesmente adicionando "think harder" ao prompt.

4. System Architecture
Nexus Clients
Chat · Agents · Workflows · REST API · Automations

Inference Orchestrator
Central entry point for all inference requests

Preference Resolver
System → User → Agent → Session → Message

Nexus Adaptive Intelligence Engine
Context Analyzer
Task and session metadata

CPU Classifier
Complexity estimation

Policy Engine
Cost and privacy constraints

Reasoning Resolver
Effort normalization

Capability Registry
Model metadata

Model Selector
Filtering and ranking


Routing Decision
Model + Provider + Reasoning + Fallback plan


Existing Nexus Provider Layer

OpenAI


Anthropic


Google


Local


Custom




Telemetry & Feedback Engine
Cost · Quality · Latency · Errors · Escalations

4.1. Architectural Constraints
O módulo deverá funcionar como uma camada intermediária entre os componentes que solicitam inferência e os provider adapters existentes.

Não deverá duplicar implementações existentes de autenticação, streaming, tool calling, gerenciamento de providers ou armazenamento de conversas.

Todos os componentes que utilizam LLMs deverão poder acessar o mesmo mecanismo de roteamento.

5. CPU Complexity Classifier
5.1. Recommended Technology
Component	Recommendation
Initial model candidate	Tamarillo Prompt Complexity Router Small
Parameters	Aproximadamente 140M
Runtime	ONNX Runtime
Execution provider	CPUExecutionProvider
Quantization	INT8, quando disponível
GPU	Not required
Network dependency	None after installation
Model hosting	Nexus backend or local sidecar
License	Must be validated before distribution

Modelo candidato:

Hugging Face — Prompt Complexity Router Small

A implementação não deverá depender diretamente de um modelo específico. O Tamarillo é um candidato inicial que deverá passar por validação técnica, de licença e de qualidade antes da adoção definitiva.
5.2. Classifier Abstraction
interface ComplexityClassifier {
  initialize(): Promise<void>;

  classify(
    input: ClassificationInput
  ): Promise<ClassificationResult>;

  health(): Promise<ClassifierHealth>;

  dispose(): Promise<void>;
}

interface ClassificationInput {
  text: string;
  language?: string;
}

interface ClassificationResult {
  score: number;
  confidence?: number;
  tier: ComplexityTier;
  latencyMs: number;
  classifierId: string;
  classifierVersion: string;
}

type ComplexityTier =
  | "simple"
  | "medium"
  | "complex"
  | "advanced";


O campo confidence deverá ser opcional. Nem todo classificador disponibiliza uma medida de confiança calibrada.

O score de complexidade não deverá ser interpretado automaticamente como probabilidade de acerto.
5.3. Complexity Thresholds
Valores iniciais propostos:
Tier	Score range	Description
Simple	0.00–0.15	Basic tasks
Medium	0.15–0.35	Standard tasks
Complex	0.35–0.60	Advanced tasks
Advanced	0.60–1.00	Highly demanding tasks

Complexity threshold configuration
Simple

Medium

Complex

Advanced


Simple / Medium

0.15



Medium / Complex

0.35



Complex / Advanced

0.60



 Copy threshold configuration
Os thresholds deverão ser configuráveis e versionados. Esses valores não representam uma calibração comprovada para o modelo candidato.
5.4. Runtime Requirements
O classificador deverá ser carregado uma única vez por processo ou worker dedicado.

A implementação deverá suportar inicialização no startup, warm-up, health check, timeout configurável, concorrência limitada, cache de classificação e graceful shutdown.

Não deverá carregar o modelo novamente a cada requisição.
5.5. Performance Targets
Metric	Initial target
Warm classification P50	≤ 50 ms
Warm classification P95	≤ 150 ms
Classification timeout	500 ms
Classifier availability	≥ 99.9%
GPU utilization	0%
Additional external API cost	$0
Classifier process memory target	≤ 1 GB

Esses números são metas de engenharia e deverão ser validados no hardware de deployment do Nexus.
5.6. Classifier Failure
Caso o classificador esteja indisponível, o Nexus deverá utilizar um mecanismo de fallback determinístico.
type ClassifierFallback =
  | "heuristic"
  | "previous_session_classification"
  | "default_tier";


A falha do classificador não deverá interromper todo o sistema de inferência.

O fallback não poderá ignorar requisitos de capacidade, privacidade ou orçamento.

6. Context-Aware Classification
6.1. Context Minimization
O Nexus não deverá enviar automaticamente todo o histórico da conversa ao classificador.

A classificação deverá utilizar contexto progressivo.
Level	Input
L0	Current user message
L1	Message + task metadata
L2	Message + relevant recent interaction
L3	Message + existing session summary

6.2. Context Selection Rules
Condition	Action
New independent request	L0 ou L1
Short contextual message	L2
Existing active task	Reuse previous classification when appropriate
Ambiguous task transition	L2 ou L3
Long-running workflow	Existing task summary
Tool execution continuation	Preserve active routing decision
User requests a different task	Reclassify
Explicit model and reasoning	Skip complexity classification when unnecessary

Exemplos de mensagens que exigem análise contextual incluem "continue", "sim", "faça isso", "corrija o erro", "use a segunda opção" e "agora implemente".
6.3. Routing Context Interface
interface RoutingContext {
  requestId: string;
  userId: string;
  agentId?: string;
  sessionId?: string;
  workflowId?: string;

  message: string;

  agent?: {
    domain?: string;
    preferredModel?: string;
    requiredCapabilities?: string[];
  };

  session?: {
    taskId?: string;
    taskSummary?: string;
    previousModelId?: string;
    previousComplexity?: number;
    previousReasoning?: ReasoningLevel;
    activeTask?: boolean;
    taskChanged?: boolean;
  };

  requirements: {
    tools: boolean;
    vision: boolean;
    audio: boolean;
    structuredOutput: boolean;
    streaming: boolean;
    contextTokens: number;
    estimatedOutputTokens: number;
    attachmentCount: number;
  };

  constraints: {
    localOnly: boolean;
    allowedProviders?: string[];
    blockedProviders?: string[];
    maxRequestCost?: number;
    maxLatencyMs?: number;
  };

  preferences: InferencePreferences;
}


O objeto completo deverá ser utilizado pelo Policy Engine. Apenas o texto selecionado pelo Context Analyzer deverá ser enviado ao classificador ONNX.
6.4. Context Budget
classification_context:
  default_max_tokens: 512
  expanded_max_tokens: 1024
  include_system_prompt: false
  include_full_history: false
  include_raw_tool_results: false
  include_session_summary: true
  include_recent_relevant_turns: true


Os limites efetivos deverão respeitar a janela de entrada suportada pelo classificador.

Caso o prompt seja truncado, a informação deverá ser registrada na telemetria.

O Nexus deverá aproveitar resumos existentes da sessão, evitando chamar um LLM exclusivamente para gerar um resumo a cada classificação.

7. Model Capability Registry
O roteamento inteligente depende de um catálogo centralizado de modelos e suas capacidades.

O registry deverá estender, sempre que possível, o cadastro de modelos existente no Nexus.
7.1. Model Definition
interface ModelDefinition {
  id: string;
  displayName: string;
  providerId: string;
  providerModelId: string;

  enabled: boolean;
  routingEnabled: boolean;

  deployment: {
    type: "local" | "cloud" | "private";
    trustZone?: string;
    endpointId: string;
  };

  capabilities: {
    chat: boolean;
    coding: boolean;
    reasoning: boolean;
    toolCalling: boolean;
    parallelToolCalling: boolean;
    vision: boolean;
    audioInput: boolean;
    audioOutput: boolean;
    structuredOutput: boolean;
    streaming: boolean;
    promptCaching: boolean;
  };

  reasoning: {
    supported: boolean;
    supportedLevels: ReasoningLevel[];
    defaultLevel?: ReasoningLevel;
    mapping: Record<string, unknown>;
  };

  limits: {
    contextWindow: number;
    maxOutputTokens: number;
    maxConcurrentRequests?: number;
  };

  quality: {
    general: number;
    coding: number;
    reasoning: number;
    toolCalling: number;
    writing: number;
    research: number;
    multilingual: number;
  };

  pricing: {
    currency: string;
    inputPerMillion: number | null;
    outputPerMillion: number | null;
    cachedInputPerMillion?: number;
    cacheWritePerMillion?: number;
    reasoningPerMillion?: number;
    localCostPerRequest?: number;
    lastUpdatedAt?: string;
  };

  routing: {
    minimumTier: ComplexityTier;
    maximumTier: ComplexityTier;
    priority: number;
    allowAutomaticSelection: boolean;
    allowFallback: boolean;
  };
}


7.2. Model Capability Discovery
O Nexus deverá suportar três fontes de metadados: configuração manual, importação de catálogos de providers e resultados de testes internos.

Metadados deverão possuir origem, data de atualização e versão.

Informações desconhecidas não deverão ser tratadas automaticamente como capacidades suportadas.
7.3. Administrative Interface
Model Registry

5 models · Example configuration
Model	Tier	Tools	Routing
Local Small MLX	Simple		Enabled
Local Large MLX	Complex		Enabled
Cloud Economy Provider A	Medium		Enabled
Cloud Advanced Provider B	Advanced		Enabled
Cloud Reasoning Provider C	Advanced		Enabled


O administrador deverá poder habilitar ou desabilitar modelos para roteamento automático, definir custos, capacidades, qualidade por domínio, limites de contexto, níveis de reasoning e participação em fallback.

8. Routing Decision Engine
8.1. Decision Pipeline
#chatgpt-mermaid-_r_1ag_{font-family:-apple-system-body,ui-sans-serif,-apple-system,system-ui,"Segoe UI",Helvetica,"Apple Color Emoji",Arial,sans-serif,"Segoe UI Emoji","Segoe UI Symbol";font-size:16px;fill:rgb(13, 13, 13);}@keyframes edge-animation-frame{from{stroke-dashoffset:0;}}@keyframes dash{to{stroke-dashoffset:0;}}#chatgpt-mermaid-_r_1ag_ .edge-animation-slow{stroke-dasharray:9,5!important;stroke-dashoffset:900;animation:dash 50s linear infinite;stroke-linecap:round;}#chatgpt-mermaid-_r_1ag_ .edge-animation-fast{stroke-dasharray:9,5!important;stroke-dashoffset:900;animation:dash 20s linear infinite;stroke-linecap:round;}#chatgpt-mermaid-_r_1ag_ .error-icon{fill:rgb(243, 243, 243);}#chatgpt-mermaid-_r_1ag_ .error-text{fill:rgb(13, 13, 13);stroke:rgb(13, 13, 13);}#chatgpt-mermaid-_r_1ag_ .edge-thickness-normal{stroke-width:1px;}#chatgpt-mermaid-_r_1ag_ .edge-thickness-thick{stroke-width:3.5px;}#chatgpt-mermaid-_r_1ag_ .edge-pattern-solid{stroke-dasharray:0;}#chatgpt-mermaid-_r_1ag_ .edge-thickness-invisible{stroke-width:0;fill:none;}#chatgpt-mermaid-_r_1ag_ .edge-pattern-dashed{stroke-dasharray:3;}#chatgpt-mermaid-_r_1ag_ .edge-pattern-dotted{stroke-dasharray:2;}#chatgpt-mermaid-_r_1ag_ .marker{fill:rgb(143, 143, 143);stroke:rgb(143, 143, 143);}#chatgpt-mermaid-_r_1ag_ .marker.cross{stroke:rgb(143, 143, 143);}#chatgpt-mermaid-_r_1ag_ svg{font-family:-apple-system-body,ui-sans-serif,-apple-system,system-ui,"Segoe UI",Helvetica,"Apple Color Emoji",Arial,sans-serif,"Segoe UI Emoji","Segoe UI Symbol";font-size:16px;}#chatgpt-mermaid-_r_1ag_ p{margin:0;}#chatgpt-mermaid-_r_1ag_ .label{font-family:-apple-system-body,ui-sans-serif,-apple-system,system-ui,"Segoe UI",Helvetica,"Apple Color Emoji",Arial,sans-serif,"Segoe UI Emoji","Segoe UI Symbol";color:rgb(13, 13, 13);}#chatgpt-mermaid-_r_1ag_ .cluster-label text{fill:rgb(13, 13, 13);}#chatgpt-mermaid-_r_1ag_ .cluster-label span{color:rgb(13, 13, 13);}#chatgpt-mermaid-_r_1ag_ .cluster-label span p{background-color:transparent;}#chatgpt-mermaid-_r_1ag_ .label text,#chatgpt-mermaid-_r_1ag_ span{fill:rgb(13, 13, 13);color:rgb(13, 13, 13);}#chatgpt-mermaid-_r_1ag_ .node rect,#chatgpt-mermaid-_r_1ag_ .node circle,#chatgpt-mermaid-_r_1ag_ .node ellipse,#chatgpt-mermaid-_r_1ag_ .node polygon,#chatgpt-mermaid-_r_1ag_ .node path{fill:rgb(222, 234, 251);stroke:rgb(83, 154, 248);stroke-width:1px;}#chatgpt-mermaid-_r_1ag_ .rough-node .label text,#chatgpt-mermaid-_r_1ag_ .node .label text,#chatgpt-mermaid-_r_1ag_ .image-shape .label,#chatgpt-mermaid-_r_1ag_ .icon-shape .label{text-anchor:middle;}#chatgpt-mermaid-_r_1ag_ .node .katex path{fill:#000;stroke:#000;stroke-width:1px;}#chatgpt-mermaid-_r_1ag_ .rough-node .label,#chatgpt-mermaid-_r_1ag_ .node .label,#chatgpt-mermaid-_r_1ag_ .image-shape .label,#chatgpt-mermaid-_r_1ag_ .icon-shape .label{text-align:center;}#chatgpt-mermaid-_r_1ag_ .node.clickable{cursor:pointer;}#chatgpt-mermaid-_r_1ag_ .root .anchor path{fill:rgb(143, 143, 143)!important;stroke-width:0;stroke:rgb(143, 143, 143);}#chatgpt-mermaid-_r_1ag_ .arrowheadPath{fill:rgb(143, 143, 143);}#chatgpt-mermaid-_r_1ag_ .edgePath .path{stroke:rgb(143, 143, 143);stroke-width:1px;}#chatgpt-mermaid-_r_1ag_ .flowchart-link{stroke:rgb(143, 143, 143);fill:none;}#chatgpt-mermaid-_r_1ag_ .edgeLabel{background-color:rgb(252, 252, 252);text-align:center;}#chatgpt-mermaid-_r_1ag_ .edgeLabel p{background-color:rgb(252, 252, 252);}#chatgpt-mermaid-_r_1ag_ .edgeLabel rect{opacity:0.5;background-color:rgb(252, 252, 252);fill:rgb(252, 252, 252);}#chatgpt-mermaid-_r_1ag_ .labelBkg{background-color:rgba(252, 252, 252, 0.5);}#chatgpt-mermaid-_r_1ag_ .cluster rect{fill:rgb(243, 243, 243);stroke:rgba(0, 0, 0, 0.1);stroke-width:1px;}#chatgpt-mermaid-_r_1ag_ .cluster text{fill:rgb(13, 13, 13);}#chatgpt-mermaid-_r_1ag_ .cluster span{color:rgb(13, 13, 13);}#chatgpt-mermaid-_r_1ag_ div.mermaidTooltip{position:absolute;text-align:center;max-width:200px;padding:2px;font-family:-apple-system-body,ui-sans-serif,-apple-system,system-ui,"Segoe UI",Helvetica,"Apple Color Emoji",Arial,sans-serif,"Segoe UI Emoji","Segoe UI Symbol";font-size:12px;background:rgb(243, 243, 243);border:1px solid rgba(0, 0, 0, 0.1);border-radius:2px;pointer-events:none;z-index:100;}#chatgpt-mermaid-_r_1ag_ .flowchartTitleText{text-anchor:middle;font-size:18px;fill:rgb(13, 13, 13);}#chatgpt-mermaid-_r_1ag_ rect.text{fill:none;stroke-width:0;}#chatgpt-mermaid-_r_1ag_ .icon-shape,#chatgpt-mermaid-_r_1ag_ .image-shape{background-color:rgb(252, 252, 252);text-align:center;}#chatgpt-mermaid-_r_1ag_ .icon-shape p,#chatgpt-mermaid-_r_1ag_ .image-shape p{background-color:rgb(252, 252, 252);padding:2px;}#chatgpt-mermaid-_r_1ag_ .icon-shape .label rect,#chatgpt-mermaid-_r_1ag_ .image-shape .label rect{opacity:0.5;background-color:rgb(252, 252, 252);fill:rgb(252, 252, 252);}#chatgpt-mermaid-_r_1ag_ .label-icon{display:inline-block;height:1em;overflow:visible;vertical-align:-0.125em;}#chatgpt-mermaid-_r_1ag_ .node .label-icon path{fill:currentColor;stroke:revert;stroke-width:revert;}#chatgpt-mermaid-_r_1ag_ .node .neo-node{stroke:rgb(83, 154, 248);}#chatgpt-mermaid-_r_1ag_ [data-look="neo"].node rect,#chatgpt-mermaid-_r_1ag_ [data-look="neo"].cluster rect,#chatgpt-mermaid-_r_1ag_ [data-look="neo"].node polygon{stroke:url(#chatgpt-mermaid-_r_1ag_-gradient);filter:drop-shadow( 1px 2px 2px rgba(185,185,185,1));}#chatgpt-mermaid-_r_1ag_ [data-look="neo"].swimlane.cluster rect{filter:none;}#chatgpt-mermaid-_r_1ag_ [data-look="neo"].node path{stroke:url(#chatgpt-mermaid-_r_1ag_-gradient);stroke-width:1px;}#chatgpt-mermaid-_r_1ag_ [data-look="neo"].node .outer-path{filter:drop-shadow( 1px 2px 2px rgba(185,185,185,1));}#chatgpt-mermaid-_r_1ag_ [data-look="neo"].node .neo-line path{stroke:rgb(83, 154, 248);filter:none;}#chatgpt-mermaid-_r_1ag_ [data-look="neo"].node circle{stroke:url(#chatgpt-mermaid-_r_1ag_-gradient);filter:drop-shadow( 1px 2px 2px rgba(185,185,185,1));}#chatgpt-mermaid-_r_1ag_ [data-look="neo"].node circle .state-start{fill:#000000;}#chatgpt-mermaid-_r_1ag_ [data-look="neo"].icon-shape .icon{fill:url(#chatgpt-mermaid-_r_1ag_-gradient);filter:drop-shadow( 1px 2px 2px rgba(185,185,185,1));}#chatgpt-mermaid-_r_1ag_ [data-look="neo"].icon-shape .icon-neo path{stroke:url(#chatgpt-mermaid-_r_1ag_-gradient);filter:drop-shadow( 1px 2px 2px rgba(185,185,185,1));}#chatgpt-mermaid-_r_1ag_ .node text{font-size:14px;font-weight:600;letter-spacing:normal;fill:rgb(0, 79, 153);}#chatgpt-mermaid-_r_1ag_ .edgeLabels text{font-size:13px;font-weight:600;letter-spacing:-0.08px;fill:rgb(0, 79, 153);}#chatgpt-mermaid-_r_1ag_ .node tspan[font-weight="normal"],#chatgpt-mermaid-_r_1ag_ .edgeLabels tspan[font-weight="normal"]{font-weight:600;}#chatgpt-mermaid-_r_1ag_ .edgeLabel .label rect{opacity:1;rx:13px;ry:13px;fill:rgb(245, 250, 255);stroke:rgb(206, 219, 229);stroke-width:1px;}#chatgpt-mermaid-_r_1ag_ .node rect,#chatgpt-mermaid-_r_1ag_ .node circle,#chatgpt-mermaid-_r_1ag_ .node ellipse,#chatgpt-mermaid-_r_1ag_ .node polygon,#chatgpt-mermaid-_r_1ag_ .node path{fill:rgb(229, 243, 255);stroke:rgba(0, 0, 0, 0.1);stroke-width:1px;}#chatgpt-mermaid-_r_1ag_ .node rect{rx:16px;ry:16px;}#chatgpt-mermaid-_r_1ag_ .mermaid-decision .label-container{fill:rgb(245, 250, 255);stroke:rgb(206, 219, 229);stroke-dasharray:2,2;}#chatgpt-mermaid-_r_1ag_ .edgePaths .flowchart-link{stroke:rgb(143, 143, 143);stroke-width:1px;stroke-linecap:round;stroke-linejoin:round;}#chatgpt-mermaid-_r_1ag_ .marker{fill:rgb(143, 143, 143);stroke:rgb(143, 143, 143);}#chatgpt-mermaid-_r_1ag_ :root{--mermaid-font-family:-apple-system-body,ui-sans-serif,-apple-system,system-ui,"Segoe UI",Helvetica,"Apple Color Emoji",Arial,sans-serif,"Segoe UI Emoji","Segoe UI Symbol";}Incoming RequestResolve PreferencesApply AdministrativeConstraintsAnalyze Context andRequirementsManual Model?Validate Selected ModelReuse Active Task Routing?Validate Previous ModelClassify ComplexityResolve Routing PolicyFilter Eligible ModelsEvaluate Model andReasoning PairsRank CandidatesSelect Best CandidateResolve Effective ReasoningValidate Estimated CostCreate Routing DecisionExecute via ProviderRecord TelemetryYesNoYesNo





8.2. Hard Filters
Antes de calcular qualquer ranking, o sistema deverá eliminar modelos incompatíveis.
Filter	Requirement
Enabled	Model and provider must be enabled
Availability	Provider must be operational
Privacy	Deployment must satisfy trust policy
Context	Sufficient context window
Output	Sufficient output capacity
Tools	Required tool calling support
Modality	Required image/audio support
Structured output	Required response format support
Reasoning	Requested reasoning must be supported
Quality	Minimum domain quality threshold
Budget	Estimated execution must fit budget
Access	User must be authorized to use model

Nenhuma pontuação elevada poderá compensar a violação de um hard filter.
8.3. Ranking Formula
Os candidatos elegíveis deverão ser classificados por uma fórmula configurável.
\[
S = w_qQ + w_cC + w_lL + w_rR
\]

Onde:
Variable	Definition
Q	Estimated task quality
C	Cost efficiency
L	Latency efficiency
R	Execution reliability
w	Policy-specific weights

Todos os fatores deverão ser normalizados entre zero e um.
8.4. Default Policy Weights
Factor	Economy	Balanced	Performance
Quality	25%	40%	65%
Cost efficiency	55%	30%	5%
Latency	10%	15%	10%
Reliability	10%	15%	20%

Esses pesos deverão ser configuráveis pelo administrador.

No modo Economy, após aplicar a qualidade mínima, o custo esperado deverá ser o principal critério. O ranking ponderado poderá servir como desempate ou incorporar riscos de falha.
8.5. Routing Simulation
O exemplo abaixo demonstra como a mesma lista de modelos pode produzir resultados diferentes dependendo da política selecionada.
Model selection simulator

EconomyBalancedPerformance

Minimum quality requirement
65%



[ ] Restrict to local infrastructure

Local Large


Selected




Quality: 83% · Estimated cost: $0.0010
Cloud Economy

0.830



Quality: 78% · Estimated cost: $0.0030
Local Small

0.781



Quality: 65% · Estimated cost: $0.0002
Cloud Advanced

0.768



Quality: 93% · Estimated cost: $0.0150
Cloud Premium

0.672



Quality: 98% · Estimated cost: $0.0400
Illustrative model data, not measured provider performance.
8.6. Model and Reasoning Joint Optimization
O sistema deverá considerar a combinação de modelo e reasoning como candidato de execução.

Por exemplo:
Candidate	Model	Reasoning
A	Local Large	High
B	Cloud Economy	High
C	Cloud Advanced	Medium
D	Cloud Premium	Low

Cada combinação possui custo, qualidade esperada e latência diferentes.

Se o reasoning for explicitamente selecionado pelo usuário, somente combinações compatíveis com essa escolha deverão ser consideradas.

9. Session Affinity
9.1. Objective
Evitar mudanças desnecessárias de modelo durante uma tarefa em andamento.

O sistema deverá manter afinidade com a tarefa, não necessariamente com toda a conversa.
9.2. Session Routing State
interface SessionRoutingState {
  sessionId: string;
  activeTaskId?: string;

  selectedModelId: string;
  selectedProviderId: string;

  complexityScore: number;
  complexityTier: ComplexityTier;

  effectivePolicy: RoutingPolicy;
  effectiveReasoning: ReasoningLevel;

  classificationVersion: string;
  consecutiveFailures: number;
  escalationCount: number;

  createdAt: string;
  updatedAt: string;
  expiresAt?: string;
}


9.3. Reclassification Triggers
Event	Reclassify?
New independent task	Yes
"User says ""continue"""	Usually no
User confirms previous instruction	Usually no
Tool result received	No
Agent enters next step of same task	No, unless requirements change
User changes routing policy	Yes
User changes reasoning	Re-resolve reasoning
User selects another model	Apply override
Context exceeds model capacity	Re-evaluate model
Repeated execution failure	Evaluate escalation
Provider becomes unavailable	Evaluate fallback

9.4. Agent Execution Lock
Durante um ciclo de execução de ferramentas, o modelo selecionado deverá permanecer estável sempre que possível.
session_affinity:
  enabled: true
  scope: task
  lock_during_tool_execution: true
  reclassify_on_task_change: true
  reclassify_on_user_override: true
  allow_failure_escalation: true
  inactivity_timeout_minutes: 30


A troca de modelo durante uma execução deverá considerar a compatibilidade das mensagens de tool calling e o estado das operações já realizadas.

10. User Preferences and Override Hierarchy
10.1. Preference Scope
type PreferenceScope =
  | "system"
  | "user"
  | "agent"
  | "session"
  | "request";

type RoutingPolicy =
  | "auto"
  | "economy"
  | "balanced"
  | "performance"
  | "local_only";

interface InferencePreferences {
  model: string | "auto";
  routing: RoutingPolicy;
  reasoning: ReasoningLevel;

  allowFallback?: boolean;
  allowEscalation?: boolean;
  maxRequestCost?: number;
}


10.2. Resolution Priority
Administrative Constraints
Security, privacy, permissions and budgets

Message Override
Current request only

Session Settings
Current conversation

Agent Settings
Agent-specific defaults

User Preferences
Personal defaults

System Defaults
Global Nexus defaults

A resolução deverá acontecer campo a campo, e não pela substituição integral do objeto de preferências.

Exemplo: uma mensagem poderá sobrescrever apenas o reasoning e continuar utilizando a política de roteamento definida pelo agente.
10.3. Inheritance vs Automatic
É importante diferenciar:
Value	Meaning
undefined	Inherit from previous preference scope
auto	Explicitly enable automatic behavior
economy	Explicitly select Economy policy
high	Explicitly select High reasoning

A interface administrativa deverá apresentar a opção Inherit default onde existir herança de configuração.

11. Cost Management Engine
11.1. Estimated Request Cost
O sistema deverá calcular o custo estimado antes da execução.
\[
C_{total} = C_{input}+C_{output}+C_{reasoning}+C_{tools}+C_{retry}
\]

Os tokens de entrada deverão considerar o contexto efetivamente enviado ao modelo, não apenas a última mensagem do usuário.

O cálculo deverá evitar contabilizar reasoning duas vezes quando o provedor já o inclui nos tokens de saída.
11.2. Cost Estimation Interface
interface CostEstimate {
  currency: string;

  inputTokens: number;
  estimatedOutputTokens: number;
  estimatedReasoningTokens?: number;

  inputCost: number;
  outputCost: number;
  reasoningCost?: number;
  toolCost?: number;
  retryAllowance?: number;

  estimatedTotal: number;
  estimatedUpperBound?: number;

  pricingVersion: string;
  confidence?: number;
}


11.3. Budget Controls
Budget scope	Description
Request	Maximum cost per inference
Task	Maximum cumulative task cost
Session	Maximum conversation cost
Agent	Agent-specific budget
User	User-specific budget
Workspace	Organization budget
System	Global spending limit

Para execuções concorrentes, o Nexus deverá reservar orçamento de maneira atômica antes de realizar chamadas pagas.

Após a execução, o custo estimado deverá ser reconciliado com o custo real reportado pelo provedor.
11.4. Local Model Cost
Modelos locais não deverão necessariamente ser considerados como custo operacional zero.

O Nexus poderá suportar estimativas de consumo elétrico, custo de infraestrutura, tempo de processamento e custo de oportunidade.

O custo de API e o custo operacional estimado deverão ser registrados separadamente.
11.5. Unknown Pricing
Modelos com preços desconhecidos deverão ser identificados explicitamente.

Não deverão ser considerados gratuitos.

Em ambientes com limites rígidos de orçamento, modelos com custo desconhecido poderão ser excluídos do roteamento automático.

12. Fallback and Automatic Escalation
12.1. Distinction
Mechanism	Purpose
Retry	Repeat execution with same model
Fallback	Switch to another compatible model/provider
Escalation	Increase model capability or reasoning effort

12.2. Failure Handling
Failure	Recommended action
Rate limit	Retry with backoff or provider fallback
Provider unavailable	Fallback
Invalid structured output	Repair or escalation
Invalid tool arguments	Validate, retry or escalate
Context overflow	Select larger context model
Repeated reasoning failure	Increase reasoning or model tier
Request timeout	Retry or compatible fallback
Budget exceeded	Stop or select affordable candidate
Authentication failure	Disable affected provider temporarily
No eligible local model	Return explicit error

12.3. Escalation Configuration
escalation:
  enabled: true

  max_retries_per_model: 1
  max_model_escalations: 2
  max_total_attempts: 4

  allow_reasoning_escalation: true
  allow_model_escalation: true
  allow_provider_fallback: true

  respect_manual_model_selection: true
  respect_explicit_reasoning: true
  respect_privacy_constraints: true
  respect_budget_constraints: true

  exponential_backoff: true


12.4. Tool Execution Safety
O sistema deverá manter um ledger das ferramentas executadas durante cada tarefa.
interface ToolExecutionRecord {
  executionId: string;
  taskId: string;
  toolName: string;
  argumentsHash: string;

  status:
    | "pending"
    | "running"
    | "completed"
    | "failed"
    | "unknown";

  sideEffect: boolean;
  idempotencyKey?: string;
  resultReference?: string;
}


Uma operação externa já concluída não deverá ser repetida automaticamente apenas porque o modelo foi substituído.

Operações com resultado desconhecido deverão ser verificadas antes de qualquer retry.

13. Frontend Specification
13.1. Chat Composer
A interface deverá apresentar controles compactos, evitando aumentar desnecessariamente a complexidade visual do chat.
Nexus



How can I help you?
Master

✦ Auto model
Automatic
Reasoning: Auto


Apply settings to
Next message


Generated inference preferences{
  "model": "auto",
  "routing": "auto",
  "reasoning": "auto",
  "scope": "request"
}

 Copy configuration
13.2. UI Behavior
Control	Requirement
Model selector	List available and authorized models
Routing selector	Show all five policies
Reasoning selector	Show compatible reasoning levels
Scope selector	Control persistence
Tooltips	Explain cost, quality and privacy implications
Conflict detection	Prevent incompatible combinations
Accessibility	Keyboard navigation and screen-reader labels
Persistence	Restore saved preferences
Mobile	Compact controls or overflow menu

13.3. Manual Model Selection
Quando o usuário selecionar manualmente um modelo, a interface deverá indicar que a seleção automática está desabilitada.

Economy, Balanced e Performance poderão ficar visualmente desabilitados como critérios de seleção, mantendo-se as restrições de orçamento e privacidade.

Local only deverá continuar sendo validado.
13.4. Response Metadata
Cada resposta deverá apresentar metadados resumidos e permitir inspeção detalhada.
Master

Based on the current architecture, I recommend introducing an asynchronous processing layer and a centralized model capability registry.
Auto routed

· Cloud Advanced

· High reasoning

· $0.0084


Os valores acima são ilustrativos.
13.5. Retry With
A interface deverá permitir reexecutar uma resposta utilizando outra configuração.
Action	Behavior
Higher reasoning	Increase supported reasoning level
Performance mode	Re-route using Performance
Economy mode	Re-route using Economy
Local only	Re-route using local models
Select another model	Manual model override
Regenerate	Repeat with current preferences

O retry deverá criar uma nova tentativa vinculada à requisição original, preservando o histórico de custos e decisões.

14. API Specification
14.1. Suggested Endpoints
Os caminhos deverão ser adaptados às convenções existentes do Nexus.
Method	Endpoint	Purpose
POST	/api/v1/routing/classify	Classify complexity
POST	/api/v1/routing/preview	Preview routing decision
GET	/api/v1/routing/policies	List policies
GET	/api/v1/routing/models	List eligible models
GET	/api/v1/routing/decisions/:id	Inspect routing decision
GET	/api/v1/routing/health	Routing health
GET	/api/v1/routing/analytics	Routing analytics
PUT	/api/v1/routing/settings	Update authorized settings
POST	/api/v1/routing/feedback	Record quality feedback

14.2. Routing Preview Request
{
  "agent_id": "swe",
  "session_id": "session_123",
  "message": "Refactor the authentication service",
  "inference": {
    "model": "auto",
    "routing": "economy",
    "reasoning": "high"
  },
  "requirements": {
    "tools": true,
    "structured_output": false,
    "context_tokens": 18500
  }
}


14.3. Routing Decision Response
{
  "decision_id": "route_123",
  "status": "resolved",
  "classification": {
    "score": 0.78,
    "tier": "advanced",
    "classifier": "cpu-classifier",
    "classifier_version": "1.0.0",
    "latency_ms": 24,
    "context_level": "L1"
  },
  "selection": {
    "model_id": "cloud-economy",
    "provider_id": "provider-a",
    "requested_policy": "economy",
    "effective_policy": "economy",
    "requested_reasoning": "high",
    "effective_reasoning": "high",
    "selection_score": 0.87
  },
  "cost": {
    "currency": "USD",
    "estimated": 0.0048
  },
  "fallback": {
    "allowed": true,
    "candidates": [
      "cloud-advanced"
    ]
  },
  "reason_codes": [
    "COMPLEX_CODING_TASK",
    "TOOL_CALLING_REQUIRED",
    "REASONING_HIGH_SUPPORTED",
    "LOWEST_ELIGIBLE_COST"
  ]
}


14.4. Error Codes
Code	Meaning
NO_ELIGIBLE_MODEL	No model satisfies requirements
LOCAL_MODEL_UNAVAILABLE	No eligible local deployment
REASONING_UNSUPPORTED	Requested level unavailable
MODEL_POLICY_CONFLICT	Manual model conflicts with policy
CONTEXT_LIMIT_EXCEEDED	Insufficient context capacity
BUDGET_EXCEEDED	Request exceeds budget
MODEL_ACCESS_DENIED	User not authorized
PROVIDER_UNAVAILABLE	Provider cannot execute
CLASSIFIER_UNAVAILABLE	Classification service unavailable
ESCALATION_LIMIT_REACHED	Maximum escalation attempts reached

O endpoint de preview não deverá executar a tarefa nem realizar ações externas.

A decisão deverá ser revalidada no momento da execução, pois disponibilidade e orçamento podem mudar após o preview.

15. Persistence and Data Model
15.1. Suggested Entities
Entity	Purpose
model_capabilities	Extended model metadata
routing_policies	Policy definitions and weights
inference_preferences	User, agent and session preferences
routing_decisions	Routing audit trail
classification_cache	Cached classification results
session_routing_state	Task affinity
inference_attempts	Provider execution attempts
model_performance_stats	Historical model metrics
routing_feedback	Quality feedback
budget_reservations	Concurrent budget control
classifier_versions	Classifier lifecycle and configuration

15.2. Entity Relationships
#chatgpt-mermaid-_r_25o_{font-family:-apple-system-body,ui-sans-serif,-apple-system,system-ui,"Segoe UI",Helvetica,"Apple Color Emoji",Arial,sans-serif,"Segoe UI Emoji","Segoe UI Symbol";font-size:16px;fill:rgb(13, 13, 13);}@keyframes edge-animation-frame{from{stroke-dashoffset:0;}}@keyframes dash{to{stroke-dashoffset:0;}}#chatgpt-mermaid-_r_25o_ .edge-animation-slow{stroke-dasharray:9,5!important;stroke-dashoffset:900;animation:dash 50s linear infinite;stroke-linecap:round;}#chatgpt-mermaid-_r_25o_ .edge-animation-fast{stroke-dasharray:9,5!important;stroke-dashoffset:900;animation:dash 20s linear infinite;stroke-linecap:round;}#chatgpt-mermaid-_r_25o_ .error-icon{fill:rgb(243, 243, 243);}#chatgpt-mermaid-_r_25o_ .error-text{fill:rgb(13, 13, 13);stroke:rgb(13, 13, 13);}#chatgpt-mermaid-_r_25o_ .edge-thickness-normal{stroke-width:1px;}#chatgpt-mermaid-_r_25o_ .edge-thickness-thick{stroke-width:3.5px;}#chatgpt-mermaid-_r_25o_ .edge-pattern-solid{stroke-dasharray:0;}#chatgpt-mermaid-_r_25o_ .edge-thickness-invisible{stroke-width:0;fill:none;}#chatgpt-mermaid-_r_25o_ .edge-pattern-dashed{stroke-dasharray:3;}#chatgpt-mermaid-_r_25o_ .edge-pattern-dotted{stroke-dasharray:2;}#chatgpt-mermaid-_r_25o_ .marker{fill:rgb(143, 143, 143);stroke:rgb(143, 143, 143);}#chatgpt-mermaid-_r_25o_ .marker.cross{stroke:rgb(143, 143, 143);}#chatgpt-mermaid-_r_25o_ svg{font-family:-apple-system-body,ui-sans-serif,-apple-system,system-ui,"Segoe UI",Helvetica,"Apple Color Emoji",Arial,sans-serif,"Segoe UI Emoji","Segoe UI Symbol";font-size:16px;}#chatgpt-mermaid-_r_25o_ p{margin:0;}#chatgpt-mermaid-_r_25o_ .entityBox{fill:rgb(222, 234, 251);stroke:rgb(83, 154, 248);}#chatgpt-mermaid-_r_25o_ .relationshipLabelBox{fill:rgb(243, 243, 243);opacity:0.7;background-color:rgb(243, 243, 243);}#chatgpt-mermaid-_r_25o_ .relationshipLabelBox rect{opacity:0.5;}#chatgpt-mermaid-_r_25o_ .labelBkg{background-color:rgba(243, 243, 243, 0.5);}#chatgpt-mermaid-_r_25o_ .edgeLabel{background-color:rgb(252, 252, 252);}#chatgpt-mermaid-_r_25o_ .edgeLabel .label rect{fill:rgb(252, 252, 252);}#chatgpt-mermaid-_r_25o_ .edgeLabel .label text{fill:rgb(13, 13, 13);}#chatgpt-mermaid-_r_25o_ .edgeLabel .label{fill:rgb(83, 154, 248);font-size:14px;}#chatgpt-mermaid-_r_25o_ .label{font-family:-apple-system-body,ui-sans-serif,-apple-system,system-ui,"Segoe UI",Helvetica,"Apple Color Emoji",Arial,sans-serif,"Segoe UI Emoji","Segoe UI Symbol";color:rgb(13, 13, 13);}#chatgpt-mermaid-_r_25o_ .edge-pattern-dashed{stroke-dasharray:8,8;}#chatgpt-mermaid-_r_25o_ .node rect,#chatgpt-mermaid-_r_25o_ .node circle,#chatgpt-mermaid-_r_25o_ .node ellipse,#chatgpt-mermaid-_r_25o_ .node polygon{fill:rgb(222, 234, 251);stroke:rgb(83, 154, 248);stroke-width:1px;}#chatgpt-mermaid-_r_25o_ .relationshipLine{stroke:rgb(143, 143, 143);stroke-width:1px;fill:none;}#chatgpt-mermaid-_r_25o_ .marker{fill:none!important;stroke:rgb(143, 143, 143)!important;stroke-width:1;}#chatgpt-mermaid-_r_25o_ [data-look=neo].labelBkg{background-color:rgba(243, 243, 243, 0.5);}#chatgpt-mermaid-_r_25o_ .node .neo-node{stroke:rgb(83, 154, 248);}#chatgpt-mermaid-_r_25o_ [data-look="neo"].node rect,#chatgpt-mermaid-_r_25o_ [data-look="neo"].cluster rect,#chatgpt-mermaid-_r_25o_ [data-look="neo"].node polygon{stroke:url(#chatgpt-mermaid-_r_25o_-gradient);filter:drop-shadow( 1px 2px 2px rgba(185,185,185,1));}#chatgpt-mermaid-_r_25o_ [data-look="neo"].swimlane.cluster rect{filter:none;}#chatgpt-mermaid-_r_25o_ [data-look="neo"].node path{stroke:url(#chatgpt-mermaid-_r_25o_-gradient);stroke-width:1px;}#chatgpt-mermaid-_r_25o_ [data-look="neo"].node .outer-path{filter:drop-shadow( 1px 2px 2px rgba(185,185,185,1));}#chatgpt-mermaid-_r_25o_ [data-look="neo"].node .neo-line path{stroke:rgb(83, 154, 248);filter:none;}#chatgpt-mermaid-_r_25o_ [data-look="neo"].node circle{stroke:url(#chatgpt-mermaid-_r_25o_-gradient);filter:drop-shadow( 1px 2px 2px rgba(185,185,185,1));}#chatgpt-mermaid-_r_25o_ [data-look="neo"].node circle .state-start{fill:#000000;}#chatgpt-mermaid-_r_25o_ [data-look="neo"].icon-shape .icon{fill:url(#chatgpt-mermaid-_r_25o_-gradient);filter:drop-shadow( 1px 2px 2px rgba(185,185,185,1));}#chatgpt-mermaid-_r_25o_ [data-look="neo"].icon-shape .icon-neo path{stroke:url(#chatgpt-mermaid-_r_25o_-gradient);filter:drop-shadow( 1px 2px 2px rgba(185,185,185,1));}#chatgpt-mermaid-_r_25o_ :root{--mermaid-font-family:-apple-system-body,ui-sans-serif,-apple-system,system-ui,"Segoe UI",Helvetica,"Apple Color Emoji",Arial,sans-serif,"Segoe UI Emoji","Segoe UI Symbol";}MODEL_CAPABILITIESROUTING_DECISIONSROUTING_POLICIESINFERENCE_ATTEMPTSROUTING_FEEDBACKBUDGET_RESERVATIONSCLASSIFIER_VERSIONSMODEL_PERFORMANCE_STATSSESSION_ROUTING_STATEselectedappliesexecutesreceivesreservesclassifiesmeasuresassociates





15.3. Routing Decision Record
Cada decisão deverá registrar identificadores da requisição, usuário, agente, sessão, versão do classificador, versão da política, modelo selecionado, reasoning solicitado e efetivo, candidatos descartados, códigos de decisão, custo estimado, custo real, latência, retries, escalonamentos e resultado da execução.

Não deverá ser obrigatório armazenar o conteúdo integral do prompt para fins de telemetria.

16. Caching Strategy
16.1. Classification Cache
A classificação poderá ser armazenada em cache quando o mesmo conteúdo relevante for analisado novamente.
interface ClassificationCacheKey {
  normalizedInputHash: string;
  classifierVersion: string;
  contextStrategyVersion: string;
}


O cache deverá ser invalidado quando houver alteração do classificador ou da estratégia de construção do contexto.

A classificação armazenada poderá ser convertida novamente em tier quando os thresholds forem alterados.
16.2. Routing Decision Cache
Não é recomendado armazenar indefinidamente a decisão final de roteamento, pois preços, disponibilidade, orçamento e permissões podem mudar.

A decisão poderá ser reutilizada dentro de uma tarefa ativa, desde que os hard filters sejam revalidados.
16.3. Default Configuration
cache:
  classification:
    enabled: true
    max_entries: 10000
    ttl_seconds: 3600

  model_availability:
    enabled: true
    ttl_seconds: 30

  provider_pricing:
    enabled: true
    ttl_seconds: 3600



17. Observability and Analytics
17.1. Metrics
Metric	Description
routing_requests_total	Total routed requests
routing_decision_duration_ms	Total routing latency
classification_duration_ms	Classifier latency
classification_cache_hit_rate	Classification cache efficiency
model_selection_total	Selection count by model
inference_cost_total	Actual inference spending
estimated_savings_total	Savings against defined baseline
fallback_rate	Provider/model fallback rate
escalation_rate	Capability escalation rate
tool_call_success_rate	Tool execution reliability
structured_output_success_rate	Schema compliance
reasoning_level_distribution	Reasoning usage
session_affinity_hit_rate	Routing reuse rate
routing_override_rate	User override frequency
budget_rejection_total	Requests rejected by budget
classifier_failure_total	Classifier failures

17.2. Administrative Dashboard
Adaptive Intelligence Analytics

Last 30 days
Total requests48,291

Actual inference cost$142.80

Estimated savings$469.20
76.7% vs configured baseline
Classifier P9542 ms

Escalation rate3.8%

Session affinity hit rate68.4%



Cost by routing policy

$0$20$40$60$80AutoEconomyBalancedPerformanceLocal only















Model distribution


Advanced

Economy

Local

Premium
















Daily cost trend

BaselineActual

$0$7$14$21$28MonTueWedThuFriSatSun















Dashboard mockup using simulated data.
17.3. Savings Baseline
O administrador deverá configurar o baseline utilizado para estimar economia.

Possíveis baselines incluem um modelo premium fixo, o modelo anteriormente utilizado pelo agente ou uma política histórica de seleção.

A economia deverá ser apresentada como estimativa contrafactual, não como valor financeiro efetivamente recuperado.

18. Security and Privacy
Requirement	Implementation
Provider credentials	Existing Nexus credential management
Classifier execution	Local CPU inference
Prompt logging	Disabled by default
Sensitive telemetry	Redacted or anonymized
Model access	Role-based access control
Local-only enforcement	Mandatory before every inference
Budget enforcement	Server-side validation
Tenant isolation	Mandatory
Configuration changes	Audited
Classifier downloads	Verified checksum
Model artifacts	Versioned and integrity-checked
External model code	Disabled unless explicitly approved

O texto do usuário deverá ser tratado como dado não confiável pelo classificador e pelo roteador.

Instruções contidas no prompt não deverão modificar diretamente as políticas administrativas.

A interface do usuário não será responsável pela aplicação final das restrições. Todas as validações deverão ocorrer no backend.

19. Suggested Module Structure
A estrutura abaixo é ilustrativa e assume um backend TypeScript. O desenvolvedor deverá adaptá-la à arquitetura existente do Nexus.
src/
  inference/
    orchestrator.ts

  adaptive-intelligence/
    index.ts

    classifier/
      classifier.interface.ts
      onnx-classifier.ts
      heuristic-classifier.ts
      classifier-manager.ts
      classifier-cache.ts

    context/
      context-analyzer.ts
      context-selector.ts
      task-continuity.ts

    policies/
      policy-engine.ts
      automatic-policy.ts
      economy-policy.ts
      balanced-policy.ts
      performance-policy.ts
      local-only-policy.ts

    registry/
      model-registry.ts
      capability-resolver.ts
      model-health.ts
      pricing-registry.ts

    selection/
      candidate-filter.ts
      candidate-ranker.ts
      model-selector.ts

    reasoning/
      reasoning-resolver.ts
      reasoning-adapter.interface.ts
      provider-reasoning-mapper.ts

    preferences/
      preference-resolver.ts
      preference-repository.ts

    session/
      session-affinity.ts
      routing-state.ts

    cost/
      cost-estimator.ts
      budget-manager.ts
      cost-reconciler.ts

    fallback/
      retry-manager.ts
      fallback-manager.ts
      escalation-manager.ts

    telemetry/
      routing-events.ts
      routing-metrics.ts
      routing-audit.ts

    api/
      routing.controller.ts
      routing.schemas.ts

    types/
      routing.types.ts
      classifier.types.ts
      model.types.ts

    tests/
      unit/
      integration/
      benchmark/
      security/


Se o backend utilizar Node.js, o runtime ONNX poderá ser integrado utilizando onnxruntime-node. Caso utilize Python, poderá utilizar onnxruntime.

Um microsserviço separado somente deverá ser introduzido se existirem necessidades reais de isolamento, escalabilidade ou incompatibilidade de runtime.

20. Default Configuration
adaptive_intelligence:
  enabled: true
  version: "1.0.0"

  defaults:
    model: auto
    routing: auto
    reasoning: auto
    allow_fallback: true
    allow_escalation: true

  classifier:
    enabled: true
    implementation: onnx
    model_id: prompt-complexity-router-small
    execution_provider: cpu
    quantization: int8
    preload: true
    timeout_ms: 500
    fallback: heuristic

    thresholds:
      simple: 0.15
      medium: 0.35
      complex: 0.60

  context:
    strategy: progressive
    default_max_tokens: 512
    expanded_max_tokens: 1024
    include_full_history: false
    include_session_summary: true

  routing:
    automatic:
      fallback_policy: balanced

    economy:
      quality_weight: 0.25
      cost_weight: 0.55
      latency_weight: 0.10
      reliability_weight: 0.10

    balanced:
      quality_weight: 0.40
      cost_weight: 0.30
      latency_weight: 0.15
      reliability_weight: 0.15

    performance:
      quality_weight: 0.65
      cost_weight: 0.05
      latency_weight: 0.10
      reliability_weight: 0.20

    local_only:
      allow_external_inference: false
      ranking_policy: balanced

  reasoning:
    automatic_mapping:
      simple: low
      medium: medium
      complex: medium
      advanced: high

    unsupported_behavior: reject

  session_affinity:
    enabled: true
    scope: task
    lock_during_tool_execution: true
    inactivity_timeout_minutes: 30

  escalation:
    enabled: true
    max_retries_per_model: 1
    max_model_escalations: 2
    max_total_attempts: 4
    respect_manual_model: true
    respect_explicit_reasoning: true
    respect_privacy: true
    respect_budget: true

  telemetry:
    enabled: true
    log_prompt_content: false
    record_routing_decisions: true
    record_estimated_cost: true
    record_actual_cost: true
    record_classifier_latency: true

  ui:
    show_model_selector: true
    show_routing_selector: true
    show_reasoning_selector: true
    show_message_override: true
    show_response_metadata: true
    show_retry_with: true



21. Testing Strategy
21.1. Functional Test Cases
ID	Scenario	Expected result
RT-001	Simple greeting, Auto	Eligible economical model
RT-002	Complex coding, Auto	Capable coding model
RT-003	Economy selected	Lowest expected cost satisfying requirements
RT-004	Performance selected	Highest-ranked quality candidate
RT-005	Local only selected	No external inference
RT-006	Local model unavailable	Explicit error, no cloud fallback
RT-007	Manual model selected	Selected model preserved
RT-008	Manual cloud + Local only	Conflict error
RT-009	Unsupported reasoning	Configured incompatibility handling
RT-010	"User says ""continue"""	Preserve active task routing
RT-011	User changes subject	Reclassify
RT-012	Tool calling required	Exclude unsupported models
RT-013	Image attached	Require vision capability
RT-014	Large context	Select compatible context window
RT-015	Classifier timeout	Deterministic fallback
RT-016	Provider rate limit	Controlled retry or fallback
RT-017	Invalid JSON	Repair or escalation
RT-018	Budget exceeded	Block or select permitted alternative
RT-019	Message override	Override applies to current request
RT-020	Session preference	Preference persists
RT-021	Completed external tool action	No duplicate execution
RT-022	Unknown pricing	Do not treat as free
RT-023	Concurrent budget reservations	Spending limit preserved
RT-024	Unauthorized model	Access denied
RT-025	Prompt attempts policy override	Administrative constraints preserved
RT-026	Classifier version changed	Cache invalidated
RT-027	Reasoning override only	Other preferences inherited
RT-028	Provider returns usage	Actual cost reconciled
RT-029	Manual model unavailable	No silent replacement
RT-030	Streaming interrupted	Controlled recovery without duplicate side effects

21.2. Classification Benchmark
Antes da ativação do roteamento automático em produção, deverá ser criado um dataset representativo das tarefas reais do Nexus.
Category	Suggested samples
General conversation	100
Writing and summarization	100
Coding	150
Research	100
Planning and architecture	100
Tool calling	150
Context-dependent follow-ups	100
Multilingual requests	100
Total	900

Cada amostra deverá possuir uma classificação esperada, requisitos de capacidade e, quando possível, resultados obtidos utilizando modelos de diferentes tiers.

A avaliação não deverá medir somente a concordância com a classificação humana. Deverá medir se o modelo selecionado realmente consegue executar a tarefa.
21.3. Quality Gates
Metric	Proposed initial target
Hard constraint violations	0
Local-only privacy violations	0
Duplicate external side effects	0
Routing latency P95	≤ 200 ms
Classifier latency P95	≤ 150 ms
Task success vs premium baseline	≥ 95% relative
Critical under-routing rate	≤ 2%
Cost reduction	≥ 30%
Automatic escalation rate	≤ 10%

Os objetivos de qualidade e economia deverão ser revisados após o benchmark. Não constituem garantias de desempenho.

22. Implementation Roadmap
1



Phase 1 · P0Foundation
Extend existing Model Registry

Implement classifier abstraction and ONNX runtime

Implement preference resolution

Implement hard capability filters

Implement universal reasoning mapping



2



Phase 2 · P0Intelligent Routing
Implement five routing policies

Implement candidate ranking

Implement cost estimation

Integrate with existing inference orchestrator

Add chat composer selectors



3



Phase 3 · P1Reliability & Control
Session affinity

Retry, fallback and escalation

Budget reservations

Per-agent preferences

Message-level overrides

Retry with alternative settings



4



Phase 4 · P1Observability
Routing decision audit

Cost reconciliation

Response metadata

Administrative analytics

Benchmark and calibration



5


Phase 5 · P2Adaptive Learning
Model performance scoring

Feedback-based ranking

Shadow evaluation

Domain-specific routing optimization

Optional Nexus-trained classifier




22.1. Deployment Strategy
O rollout deverá ocorrer progressivamente.
Stage	Behavior
Disabled	Existing Nexus behavior
Shadow mode	Classify and recommend without changing execution
Opt-in	Automatic routing enabled by selected users
Default enabled	Automatic routing becomes default
Adaptive	Historical performance influences ranking

O Shadow Mode é especialmente importante: permite comparar as decisões do roteador com os modelos utilizados atualmente, sem alterar o comportamento dos agentes.

23. Future Adaptive Learning
A primeira versão não deverá depender de treinamento contínuo nem reinforcement learning.

Entretanto, a arquitetura deverá permitir evolução futura.

O Nexus poderá utilizar os dados de execução para construir uma matriz de desempenho por modelo, domínio, complexidade e reasoning.
Model performance matrix
Illustrative task success ratesModel	Chat	Coding	Tools	Writing	Reasoning
Local Small	95%	58%	61%	88%	45%
Local Large	97%	85%	82%	91%	78%
Economy	97%	81%	91%	94%	76%
Advanced	98%	96%	95%	97%	94%
Premium	99%	98%	96%	98%	98%

Future metrics must be based on validated task outcomes and sufficient sample sizes.
O sistema poderá evoluir para contextual bandits, Thompson Sampling ou classificadores treinados com dados próprios.

A exploração de novos modelos deverá ocorrer dentro dos limites de qualidade, privacidade e orçamento.

A ausência de reclamações do usuário não deverá ser considerada automaticamente como sucesso da tarefa.

24. Non-Goals — Version 1
Para evitar overengineering, a primeira versão não deverá incluir treinamento obrigatório de modelos, GPU dedicada ao classificador, dependência obrigatória do LiteLLM, avaliação por outro LLM em todas as respostas, execução simultânea de múltiplos modelos para cada solicitação, substituição da camada de providers existente ou armazenamento obrigatório do histórico completo para classificação.

Esses recursos poderão ser avaliados futuramente, caso os dados demonstrem necessidade.

25. Definition of Done
Implementation acceptance checklist

0/19



[ ] CPU classifier integrated and benchmarked
[ ] Existing multi-provider architecture preserved
[ ] Automatic model selection operational
[ ] All five routing policies implemented
[ ] Universal reasoning control implemented
[ ] Provider-specific reasoning mappings validated
[ ] Model capability registry operational
[ ] User, agent, session and request overrides working
[ ] Context-aware classification implemented
[ ] Session affinity working
[ ] Privacy and budget constraints enforced
[ ] Fallback and escalation controlled
[ ] Chat composer controls implemented
[ ] Routing metadata visible to users
[ ] Administrative settings available
[ ] Cost telemetry and reconciliation operational
[ ] Functional and security tests passing
[ ] Shadow-mode evaluation completed
[ ] Documentation and rollback procedure available
 Copy checklist

26. Final Engineering Guidelines
As seguintes decisões deverão orientar o desenvolvedor durante a implementação:

Reuse before creating. Aproveitar a infraestrutura existente de providers, agentes, sessões, autenticação e telemetria.

CPU-first classification. O classificador deverá ser pequeno, rápido, local e independente da disponibilidade dos modelos generativos.

Context minimization. Não enviar todo o contexto ao classificador sem necessidade.

Capability-first selection. Eliminar modelos inadequados antes de considerar custo.

User control. Permitir que o usuário sobrescreva a seleção automática de modelo, política e reasoning.

Task affinity. Preservar a continuidade durante uma tarefa e durante loops de ferramentas.

Cost-aware execution. Considerar o custo total esperado, não apenas o preço por token.

Privacy by enforcement. Aplicar Local only como restrição obrigatória no backend.

Graceful degradation. O Nexus deverá continuar funcionando mesmo quando o classificador estiver indisponível.

Measurable improvement. Toda evolução do roteador deverá ser orientada por métricas de qualidade, custo e confiabilidade.

27. Assumptions and Validation Required
Esta especificação foi elaborada considerando o Nexus como uma plataforma multi-provider que já possui sua própria camada de abstração de modelos.

Não inspecionei o código-fonte atual do Nexus. Portanto, os nomes de módulos, endpoints, interfaces TypeScript e entidades de banco são propostas arquiteturais, não referências a componentes existentes.

O modelo Tamarillo, sua licença, os artefatos ONNX, os thresholds, os parâmetros específicos de reasoning e as metas de desempenho deverão ser validados pelo desenvolvedor antes da implementação definitiva.

A decisão arquitetural que considero mais importante é não tornar o classificador responsável diretamente pela seleção do modelo.

O classificador avalia. O Policy Engine estabelece as regras. O Model Selector decide. O Provider Adapter executa. O usuário mantém o controle.

Essa separação permitirá ao Nexus substituir o classificador, adicionar provedores, melhorar os algoritmos de seleção e evoluir para roteamento adaptativo sem precisar alterar a arquitetura dos agentes.