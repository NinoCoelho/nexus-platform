Nexus Adaptive Intelligence Engine (NAIE)
Technical Specification — Intelligent Model Routing & Reasoning Control
Property	Definition
Product	Nexus Platform
Module	Adaptive Intelligence Engine
Version	1.0.0 — Draft
Audience	Backend, Frontend, and AI Engineering
Arquitetura	Provider-agnostic
Classification	Local, CPU-only
GPU dependency	None for the classifier
LiteLLM dependency	Not required
Status	Proposed for implementation

1. Executive Summary
Implement a centralized mechanism for intelligent language-model selection in the Nexus Platform, capable of automatically analyzing the complexity of a request, identifying the task's technical requirements, and selecting the most suitable model among the available providers.

The mechanism must minimize operating costs without compromising the minimum quality required to carry out tasks, while letting the user explicitly control routing, model, and reasoning-effort preferences.

The solution must leverage the existing multi-provider infrastructure in Nexus, without requiring fundamental changes to the agent architecture.
1.1. Objetivos
- Reduce the average cost per request.
- Select models automatically based on the task's complexity and requirements.
- Use a lightweight classifier that runs exclusively on CPU.
- Allow overrides per user, agent, conversation, and message.
- Normalize the providers' different reasoning mechanisms.
- Preserve continuity during conversations and agent executions.
- Implement controlled fallback and escalation.
- Ensure that privacy and budget constraints are respected.
- Record metrics that allow a future evolution toward adaptive routing.
1.2. Architectural Principles
The agent must not depend on a specific model. The model is an execution resource selected at runtime.

The classifier must not perform the user's task. Its responsibility is to provide information for the routing decision.

The router must be deterministic whenever possible, using additional inference only when necessary.

The system must explicitly separate:
Component	Responsibility
Agent	Persona, knowledge, tools, and instructions
Classifier	Complexity estimation
Policy Engine	Preferences and constraints
Model Selector	Selection of the eligible model
Reasoning Resolver	Determination of reasoning effort
Provider Adapter	Communication with the provider
Telemetry Engine	Metrics, costs, and results

2. Functional Requirements
2.1. Model Selection
Nexus must support two model-selection modes.
Mode	Description
auto	Nexus automatically selects the most suitable model.
manual	The user explicitly selects a registered model.

In automatic mode, all models enabled for routing must be considered, regardless of provider.

In manual mode, the classifier must not interfere with model selection. However, the security, compatibility, context, budget, and reasoning validations remain mandatory.

The system must not silently replace a manually selected model. Fallback to another model must depend on an explicit configuration.
2.2. Routing Policies
The system must provide five routing policies.
Policy	Identifier	Description
Automatic	auto	Dynamically determine the best routing strategy.
Economy	economy	Minimize cost while maintaining acceptable quality.
Balanced	balanced	Balance quality, cost and latency.
Performance	performance	Prioritize quality and model capabilities.
Local only	local_only	Restrict inference to approved local infrastructure.

Automatic
The system dynamically determines the strategy by considering the task's complexity, the agent type, the technical requirements, session continuity, the available budget, and model availability.

Automatic mode may resolve internally to Economy, Balanced, or Performance.

It must not automatically resolve to a policy that violates privacy or budget constraints.
Economy
Selects the model with the lowest estimated cost among those capable of performing the task with acceptable quality.

It must consider the total expected cost of execution, including reasoning tokens, retries, and possible escalations.

It must not select an unsuitable model simply because it is free.
Balanced
Balances quality, cost, latency, and reliability.

It must be used as the fallback policy when Automatic mode lacks enough information to determine a specific strategy.
Performance
Prioritizes the model's capability for the task's domain.

It does not necessarily mean selecting the most expensive model or using maximum reasoning.
Local only
It must be implemented as a mandatory infrastructure constraint, and not merely as a weight in the ranking algorithm.

When enabled:
- No inference may be sent to external providers.
- Classification, context summarization, and quality evaluation must occur locally.
- Fallback to cloud must be prohibited.
- If no local model is eligible, return an explicit error.
- Private remote services may only be considered local if they are registered within an approved trust zone.
The policy does not automatically imply that external tools, such as web search, are blocked. For complete privacy, an additional external-tool access policy must exist.

3. Universal Reasoning Control
3.1. Reasoning Levels
Nexus must provide a universal reasoning abstraction.
Level	Identifier	Description
Automatic	auto	Automatically determine reasoning effort.
Off	off	Disable explicit reasoning when supported.
Low	low	Minimal reasoning effort.
Medium	medium	Moderate reasoning effort.
High	high	Extended reasoning effort.
Maximum	max	Highest supported reasoning effort.

Reasoning must be independent of the routing policy and model selection.
export type ReasoningLevel =
  | "auto"
  | "off"
  | "low"
  | "medium"
  | "high"
  | "max";


3.2. Provider Normalization
Each provider adapter must implement the translation between Nexus's universal level and the model's native parameters.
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

The mechanisms above represent families of parameters. The implementation must verify the specific support of each model and API version.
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
The behavior must be configurable.
type UnsupportedReasoningBehavior =
  | "reject"
  | "nearest_supported"
  | "select_alternative_model";


Situation	Expected behavior
Auto model + unsupported reasoning	Select another eligible model.
Manual model + unsupported reasoning	Report the incompatibility or ask for an adjustment.
Automatic reasoning	Use the most appropriate supported level.
Explicit reasoning off	Do not select models that mandatorily use thinking, unless explicitly authorized.
Explicit reasoning max	Use the maximum supported by the model, respecting the budget.

The system must record both the requested reasoning and the reasoning actually used.

It must not simulate reasoning support by simply adding "think harder" to the prompt.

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
The module must work as an intermediate layer between the components that request inference and the existing provider adapters.

It must not duplicate existing implementations of authentication, streaming, tool calling, provider management, or conversation storage.

All components that use LLMs must be able to access the same routing mechanism.

5. CPU Complexity Classifier
5.1. Recommended Technology
Component	Recommendation
Initial model candidate	Tamarillo Prompt Complexity Router Small
Parameters	Approximately 140M
Runtime	ONNX Runtime
Execution provider	CPUExecutionProvider
Quantization	INT8, when available
GPU	Not required
Network dependency	None after installation
Model hosting	Nexus backend or local sidecar
License	Must be validated before distribution

Candidate model:

Hugging Face — Prompt Complexity Router Small

The implementation must not depend directly on a specific model. Tamarillo is an initial candidate that must pass technical, license, and quality validation before final adoption.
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


The confidence field must be optional. Not every classifier provides a calibrated confidence measure.

The complexity score must not be automatically interpreted as the probability of being correct.
5.3. Complexity Thresholds
Proposed initial values:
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
The thresholds must be configurable and versioned. These values do not represent a proven calibration for the candidate model.
5.4. Runtime Requirements
The classifier must be loaded only once per process or dedicated worker.

The implementation must support startup initialization, warm-up, health check, configurable timeout, limited concurrency, classification cache, and graceful shutdown.

It must not reload the model on every request.
5.5. Performance Targets
Metric	Initial target
Warm classification P50	≤ 50 ms
Warm classification P95	≤ 150 ms
Classification timeout	500 ms
Classifier availability	≥ 99.9%
GPU utilization	0%
Additional external API cost	$0
Classifier process memory target	≤ 1 GB

These numbers are engineering targets and must be validated on Nexus's deployment hardware.
5.6. Classifier Failure
If the classifier is unavailable, Nexus must use a deterministic fallback mechanism.
type ClassifierFallback =
  | "heuristic"
  | "previous_session_classification"
  | "default_tier";


A classifier failure must not bring down the entire inference system.

The fallback must not ignore capability, privacy, or budget requirements.

6. Context-Aware Classification
6.1. Context Minimization
Nexus must not automatically send the entire conversation history to the classifier.

Classification must use progressive context.
Level	Input
L0	Current user message
L1	Message + task metadata
L2	Message + relevant recent interaction
L3	Message + existing session summary

6.2. Context Selection Rules
Condition	Action
New independent request	L0 or L1
Short contextual message	L2
Existing active task	Reuse previous classification when appropriate
Ambiguous task transition	L2 or L3
Long-running workflow	Existing task summary
Tool execution continuation	Preserve active routing decision
User requests a different task	Reclassify
Explicit model and reasoning	Skip complexity classification when unnecessary

Examples of messages that require contextual analysis include "continue", "yes", "do it", "fix the error", "use the second option", and "now implement".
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


The full object must be used by the Policy Engine. Only the text selected by the Context Analyzer must be sent to the ONNX classifier.
6.4. Context Budget
classification_context:
  default_max_tokens: 512
  expanded_max_tokens: 1024
  include_system_prompt: false
  include_full_history: false
  include_raw_tool_results: false
  include_session_summary: true
  include_recent_relevant_turns: true


The effective limits must respect the input window supported by the classifier.

If the prompt is truncated, this must be recorded in telemetry.

Nexus must reuse existing session summaries, avoiding calling an LLM exclusively to generate a summary for every classification.

7. Model Capability Registry
Intelligent routing depends on a centralized catalog of models and their capabilities.

The registry must extend the existing model registry in Nexus whenever possible.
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
Nexus must support three metadata sources: manual configuration, import of provider catalogs, and internal test results.

Metadata must carry a source, an update date, and a version.

Unknown information must not be automatically treated as supported capabilities.
7.3. Administrative Interface
Model Registry

5 models · Example configuration
Model	Tier	Tools	Routing
Local Small MLX	Simple		Enabled
Local Large MLX	Complex		Enabled
Cloud Economy Provider A	Medium		Enabled
Cloud Advanced Provider B	Advanced		Enabled
Cloud Reasoning Provider C	Advanced		Enabled


The administrator must be able to enable or disable models for automatic routing, and to define costs, capabilities, per-domain quality, context limits, reasoning levels, and participation in fallback.

8. Routing Decision Engine
8.1. Decision Pipeline
#chatgpt-mermaid-_r_1ag_{font-family:-apple-system-body,ui-sans-serif,-apple-system,system-ui,"Segoe UI",Helvetica,"Apple Color Emoji",Arial,sans-serif,"Segoe UI Emoji","Segoe UI Symbol";font-size:16px;fill:rgb(13, 13, 13);}@keyframes edge-animation-frame{from{stroke-dashoffset:0;}}@keyframes dash{to{stroke-dashoffset:0;}}#chatgpt-mermaid-_r_1ag_ .edge-animation-slow{stroke-dasharray:9,5!important;stroke-dashoffset:900;animation:dash 50s linear infinite;stroke-linecap:round;}#chatgpt-mermaid-_r_1ag_ .edge-animation-fast{stroke-dasharray:9,5!important;stroke-dashoffset:900;animation:dash 20s linear infinite;stroke-linecap:round;}#chatgpt-mermaid-_r_1ag_ .error-icon{fill:rgb(243, 243, 243);}#chatgpt-mermaid-_r_1ag_ .error-text{fill:rgb(13, 13, 13);stroke:rgb(13, 13, 13);}#chatgpt-mermaid-_r_1ag_ .edge-thickness-normal{stroke-width:1px;}#chatgpt-mermaid-_r_1ag_ .edge-thickness-thick{stroke-width:3.5px;}#chatgpt-mermaid-_r_1ag_ .edge-pattern-solid{stroke-dasharray:0;}#chatgpt-mermaid-_r_1ag_ .edge-thickness-invisible{stroke-width:0;fill:none;}#chatgpt-mermaid-_r_1ag_ .edge-pattern-dashed{stroke-dasharray:3;}#chatgpt-mermaid-_r_1ag_ .edge-pattern-dotted{stroke-dasharray:2;}#chatgpt-mermaid-_r_1ag_ .marker{fill:rgb(143, 143, 143);stroke:rgb(143, 143, 143);}#chatgpt-mermaid-_r_1ag_ .marker.cross{stroke:rgb(143, 143, 143);}#chatgpt-mermaid-_r_1ag_ svg{font-family:-apple-system-body,ui-sans-serif,-apple-system,system-ui,"Segoe UI",Helvetica,"Apple Color Emoji",Arial,sans-serif,"Segoe UI Emoji","Segoe UI Symbol";font-size:16px;}#chatgpt-mermaid-_r_1ag_ p{margin:0;}#chatgpt-mermaid-_r_1ag_ .label{font-family:-apple-system-body,ui-sans-serif,-apple-system,system-ui,"Segoe UI",Helvetica,"Apple Color Emoji",Arial,sans-serif,"Segoe UI Emoji","Segoe UI Symbol";color:rgb(13, 13, 13);}#chatgpt-mermaid-_r_1ag_ .cluster-label text{fill:rgb(13, 13, 13);}#chatgpt-mermaid-_r_1ag_ .cluster-label span{color:rgb(13, 13, 13);}#chatgpt-mermaid-_r_1ag_ .cluster-label span p{background-color:transparent;}#chatgpt-mermaid-_r_1ag_ .label text,#chatgpt-mermaid-_r_1ag_ span{fill:rgb(13, 13, 13);color:rgb(13, 13, 13);}#chatgpt-mermaid-_r_1ag_ .node rect,#chatgpt-mermaid-_r_1ag_ .node circle,#chatgpt-mermaid-_r_1ag_ .node ellipse,#chatgpt-mermaid-_r_1ag_ .node polygon,#chatgpt-mermaid-_r_1ag_ .node path{fill:rgb(222, 234, 251);stroke:rgb(83, 154, 248);stroke-width:1px;}#chatgpt-mermaid-_r_1ag_ .rough-node .label text,#chatgpt-mermaid-_r_1ag_ .node .label text,#chatgpt-mermaid-_r_1ag_ .image-shape .label,#chatgpt-mermaid-_r_1ag_ .icon-shape .label{text-anchor:middle;}#chatgpt-mermaid-_r_1ag_ .node .katex path{fill:#000;stroke:#000;stroke-width:1px;}#chatgpt-mermaid-_r_1ag_ .rough-node .label,#chatgpt-mermaid-_r_1ag_ .node .label,#chatgpt-mermaid-_r_1ag_ .image-shape .label,#chatgpt-mermaid-_r_1ag_ .icon-shape .label{text-align:center;}#chatgpt-mermaid-_r_1ag_ .node.clickable{cursor:pointer;}#chatgpt-mermaid-_r_1ag_ .root .anchor path{fill:rgb(143, 143, 143)!important;stroke-width:0;stroke:rgb(143, 143, 143);}#chatgpt-mermaid-_r_1ag_ .arrowheadPath{fill:rgb(143, 143, 143);}#chatgpt-mermaid-_r_1ag_ .edgePath .path{stroke:rgb(143, 143, 143);stroke-width:1px;}#chatgpt-mermaid-_r_1ag_ .flowchart-link{stroke:rgb(143, 143, 143);fill:none;}#chatgpt-mermaid-_r_1ag_ .edgeLabel{background-color:rgb(252, 252, 252);text-align:center;}#chatgpt-mermaid-_r_1ag_ .edgeLabel p{background-color:rgb(252, 252, 252);}#chatgpt-mermaid-_r_1ag_ .edgeLabel rect{opacity:0.5;background-color:rgb(252, 252, 252);fill:rgb(252, 252, 252);}#chatgpt-mermaid-_r_1ag_ .labelBkg{background-color:rgba(252, 252, 252, 0.5);}#chatgpt-mermaid-_r_1ag_ .cluster rect{fill:rgb(243, 243, 243);stroke:rgba(0, 0, 0, 0.1);stroke-width:1px;}#chatgpt-mermaid-_r_1ag_ .cluster text{fill:rgb(13, 13, 13);}#chatgpt-mermaid-_r_1ag_ .cluster span{color:rgb(13, 13, 13);}#chatgpt-mermaid-_r_1ag_ div.mermaidTooltip{position:absolute;text-align:center;max-width:200px;padding:2px;font-family:-apple-system-body,ui-sans-serif,-apple-system,system-ui,"Segoe UI",Helvetica,"Apple Color Emoji",Arial,sans-serif,"Segoe UI Emoji","Segoe UI Symbol";font-size:12px;background:rgb(243, 243, 243);border:1px solid rgba(0, 0, 0, 0.1);border-radius:2px;pointer-events:none;z-index:100;}#chatgpt-mermaid-_r_1ag_ .flowchartTitleText{text-anchor:middle;font-size:18px;fill:rgb(13, 13, 13);}#chatgpt-mermaid-_r_1ag_ rect.text{fill:none;stroke-width:0;}#chatgpt-mermaid-_r_1ag_ .icon-shape,#chatgpt-mermaid-_r_1ag_ .image-shape{background-color:rgb(252, 252, 252);text-align:center;}#chatgpt-mermaid-_r_1ag_ .icon-shape p,#chatgpt-mermaid-_r_1ag_ .image-shape p{background-color:rgb(252, 252, 252);padding:2px;}#chatgpt-mermaid-_r_1ag_ .icon-shape .label rect,#chatgpt-mermaid-_r_1ag_ .image-shape .label rect{opacity:0.5;background-color:rgb(252, 252, 252);fill:rgb(252, 252, 252);}#chatgpt-mermaid-_r_1ag_ .label-icon{display:inline-block;height:1em;overflow:visible;vertical-align:-0.125em;}#chatgpt-mermaid-_r_1ag_ .node .label-icon path{fill:currentColor;stroke:revert;stroke-width:revert;}#chatgpt-mermaid-_r_1ag_ .node .neo-node{stroke:rgb(83, 154, 248);}#chatgpt-mermaid-_r_1ag_ [data-look="neo"].node rect,#chatgpt-mermaid-_r_1ag_ [data-look="neo"].cluster rect,#chatgpt-mermaid-_r_1ag_ [data-look="neo"].node polygon{stroke:url(#chatgpt-mermaid-_r_1ag_-gradient);filter:drop-shadow( 1px 2px 2px rgba(185,185,185,1));}#chatgpt-mermaid-_r_1ag_ [data-look="neo"].swimlane.cluster rect{filter:none;}#chatgpt-mermaid-_r_1ag_ [data-look="neo"].node path{stroke:url(#chatgpt-mermaid-_r_1ag_-gradient);stroke-width:1px;}#chatgpt-mermaid-_r_1ag_ [data-look="neo"].node .outer-path{filter:drop-shadow( 1px 2px 2px rgba(185,185,185,1));}#chatgpt-mermaid-_r_1ag_ [data-look="neo"].node .neo-line path{stroke:rgb(83, 154, 248);filter:none;}#chatgpt-mermaid-_r_1ag_ [data-look="neo"].node circle{stroke:url(#chatgpt-mermaid-_r_1ag_-gradient);filter:drop-shadow( 1px 2px 2px rgba(185,185,185,1));}#chatgpt-mermaid-_r_1ag_ [data-look="neo"].node circle .state-start{fill:#000000;}#chatgpt-mermaid-_r_1ag_ [data-look="neo"].icon-shape .icon{fill:url(#chatgpt-mermaid-_r_1ag_-gradient);filter:drop-shadow( 1px 2px 2px rgba(185,185,185,1));}#chatgpt-mermaid-_r_1ag_ [data-look="neo"].icon-shape .icon-neo path{stroke:url(#chatgpt-mermaid-_r_1ag_-gradient);filter:drop-shadow( 1px 2px 2px rgba(185,185,185,1));}#chatgpt-mermaid-_r_1ag_ .node text{font-size:14px;font-weight:600;letter-spacing:normal;fill:rgb(0, 79, 153);}#chatgpt-mermaid-_r_1ag_ .edgeLabels text{font-size:13px;font-weight:600;letter-spacing:-0.08px;fill:rgb(0, 79, 153);}#chatgpt-mermaid-_r_1ag_ .node tspan[font-weight="normal"],#chatgpt-mermaid-_r_1ag_ .edgeLabels tspan[font-weight="normal"]{font-weight:600;}#chatgpt-mermaid-_r_1ag_ .edgeLabel .label rect{opacity:1;rx:13px;ry:13px;fill:rgb(245, 250, 255);stroke:rgb(206, 219, 229);stroke-width:1px;}#chatgpt-mermaid-_r_1ag_ .node rect,#chatgpt-mermaid-_r_1ag_ .node circle,#chatgpt-mermaid-_r_1ag_ .node ellipse,#chatgpt-mermaid-_r_1ag_ .node polygon,#chatgpt-mermaid-_r_1ag_ .node path{fill:rgb(229, 243, 255);stroke:rgba(0, 0, 0, 0.1);stroke-width:1px;}#chatgpt-mermaid-_r_1ag_ .node rect{rx:16px;ry:16px;}#chatgpt-mermaid-_r_1ag_ .mermaid-decision .label-container{fill:rgb(245, 250, 255);stroke:rgb(206, 219, 229);stroke-dasharray:2,2;}#chatgpt-mermaid-_r_1ag_ .edgePaths .flowchart-link{stroke:rgb(143, 143, 143);stroke-width:1px;stroke-linecap:round;stroke-linejoin:round;}#chatgpt-mermaid-_r_1ag_ .marker{fill:rgb(143, 143, 143);stroke:rgb(143, 143, 143);}#chatgpt-mermaid-_r_1ag_ :root{--mermaid-font-family:-apple-system-body,ui-sans-serif,-apple-system,system-ui,"Segoe UI",Helvetica,"Apple Color Emoji",Arial,sans-serif,"Segoe UI Emoji","Segoe UI Symbol";}Incoming RequestResolve PreferencesApply AdministrativeConstraintsAnalyze Context andRequirementsManual Model?Validate Selected ModelReuse Active Task Routing?Validate Previous ModelClassify ComplexityResolve Routing PolicyFilter Eligible ModelsEvaluate Model andReasoning PairsRank CandidatesSelect Best CandidateResolve Effective ReasoningValidate Estimated CostCreate Routing DecisionExecute via ProviderRecord TelemetryYesNoYesNo





8.2. Hard Filters
Before computing any ranking, the system must eliminate incompatible models.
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

No high score may compensate for the violation of a hard filter.
8.3. Ranking Formula
Eligible candidates must be ranked by a configurable formula.
\[
S = w_qQ + w_cC + w_lL + w_rR
\]

Where:
Variable	Definition
Q	Estimated task quality
C	Cost efficiency
L	Latency efficiency
R	Execution reliability
w	Policy-specific weights

All factors must be normalized between zero and one.
8.4. Default Policy Weights
Factor	Economy	Balanced	Performance
Quality	25%	40%	65%
Cost efficiency	55%	30%	5%
Latency	10%	15%	10%
Reliability	10%	15%	20%

These weights must be configurable by the administrator.

In Economy mode, after applying the minimum quality, the expected cost must be the main criterion. The weighted ranking may serve as a tiebreaker or incorporate failure risks.
8.5. Routing Simulation
The example below shows how the same list of models can produce different results depending on the selected policy.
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
The system must consider the model and reasoning combination as an execution candidate.

For example:
Candidate	Model	Reasoning
A	Local Large	High
B	Cloud Economy	High
C	Cloud Advanced	Medium
D	Cloud Premium	Low

Each combination has a different cost, expected quality, and latency.

If reasoning is explicitly selected by the user, only combinations compatible with that choice must be considered.

9. Session Affinity
9.1. Objective
Avoid unnecessary model changes during a task in progress.

The system must maintain affinity with the task, not necessarily with the entire conversation.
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
During a tool execution cycle, the selected model must remain stable whenever possible.
session_affinity:
  enabled: true
  scope: task
  lock_during_tool_execution: true
  reclassify_on_task_change: true
  reclassify_on_user_override: true
  allow_failure_escalation: true
  inactivity_timeout_minutes: 30


Switching models during an execution must take into account the compatibility of tool-calling messages and the state of the operations already performed.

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

Resolution must happen field by field, and not by replacing the whole preferences object.

Example: a message may override only the reasoning and keep using the routing policy defined by the agent.
10.3. Inheritance vs Automatic
It is important to distinguish:
Value	Meaning
undefined	Inherit from previous preference scope
auto	Explicitly enable automatic behavior
economy	Explicitly select Economy policy
high	Explicitly select High reasoning

The administrative interface must present the Inherit default option wherever configuration inheritance exists.

11. Cost Management Engine
11.1. Estimated Request Cost
The system must calculate the estimated cost before execution.
\[
C_{total} = C_{input}+C_{output}+C_{reasoning}+C_{tools}+C_{retry}
\]

Input tokens must account for the context actually sent to the model, not just the user's last message.

The calculation must avoid counting reasoning twice when the provider already includes it in the output tokens.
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

For concurrent executions, Nexus must reserve budget atomically before making paid calls.

After execution, the estimated cost must be reconciled with the actual cost reported by the provider.
11.4. Local Model Cost
Local models must not necessarily be considered zero operating cost.

Nexus may support estimates of power consumption, infrastructure cost, processing time, and opportunity cost.

API cost and estimated operating cost must be recorded separately.
11.5. Unknown Pricing
Models with unknown pricing must be explicitly identified.

They must not be considered free.

In environments with hard budget limits, models with unknown cost may be excluded from automatic routing.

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
The system must maintain a ledger of the tools executed during each task.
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


An already-completed external operation must not be automatically repeated just because the model was replaced.

Operations with an unknown result must be verified before any retry.

13. Frontend Specification
13.1. Chat Composer
The interface must present compact controls, avoiding needlessly increasing the visual complexity of the chat.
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
When the user manually selects a model, the interface must indicate that automatic selection is disabled.

Economy, Balanced, and Performance may appear visually disabled as selection criteria, while budget and privacy constraints are maintained.

Local only must continue to be validated.
13.4. Response Metadata
Each response must present summary metadata and allow detailed inspection.
Master

Based on the current architecture, I recommend introducing an asynchronous processing layer and a centralized model capability registry.
Auto routed

· Cloud Advanced

· High reasoning

· $0.0084


The values above are illustrative.
13.5. Retry With
The interface must allow re-running a response using another configuration.
Action	Behavior
Higher reasoning	Increase supported reasoning level
Performance mode	Re-route using Performance
Economy mode	Re-route using Economy
Local only	Re-route using local models
Select another model	Manual model override
Regenerate	Repeat with current preferences

The retry must create a new attempt linked to the original request, preserving the history of costs and decisions.

14. API Specification
14.1. Suggested Endpoints
The paths must be adapted to Nexus's existing conventions.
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

The preview endpoint must not execute the task or perform external actions.

The decision must be revalidated at execution time, since availability and budget may change after the preview.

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
Each decision must record the request, user, agent, and session identifiers, classifier version, policy version, selected model, requested and effective reasoning, discarded candidates, decision codes, estimated cost, actual cost, latency, retries, escalations, and execution result.

Storing the full prompt content must not be mandatory for telemetry purposes.

16. Caching Strategy
16.1. Classification Cache
The classification may be cached when the same relevant content is analyzed again.
interface ClassificationCacheKey {
  normalizedInputHash: string;
  classifierVersion: string;
  contextStrategyVersion: string;
}


The cache must be invalidated when the classifier or the context-building strategy changes.

The stored classification may be converted back into a tier when the thresholds are changed.
16.2. Routing Decision Cache
Storing the final routing decision indefinitely is not recommended, since prices, availability, budget, and permissions may change.

The decision may be reused within an active task, provided the hard filters are revalidated.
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
The administrator must configure the baseline used to estimate savings.

Possible baselines include a fixed premium model, the model previously used by the agent, or a historical selection policy.

Savings must be presented as a counterfactual estimate, not as financial value actually recovered.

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

The user's text must be treated as untrusted data by the classifier and by the router.

Instructions contained in the prompt must not directly modify administrative policies.

The user interface will not be responsible for the final enforcement of constraints. All validations must occur in the backend.

19. Suggested Module Structure
The structure below is illustrative and assumes a TypeScript backend. The developer must adapt it to Nexus's existing architecture.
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


If the backend uses Node.js, the ONNX runtime may be integrated using onnxruntime-node. If it uses Python, it may use onnxruntime.

A separate microservice must only be introduced if there are real needs for isolation, scalability, or runtime incompatibility.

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
Before enabling automatic routing in production, a representative dataset of real Nexus tasks must be created.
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

Each sample must have an expected classification, capability requirements, and, when possible, results obtained using models of different tiers.

The evaluation must not only measure agreement with human classification. It must measure whether the selected model can actually perform the task.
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

The quality and savings targets must be reviewed after the benchmark. They do not constitute performance guarantees.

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
The rollout must happen progressively.
Stage	Behavior
Disabled	Existing Nexus behavior
Shadow mode	Classify and recommend without changing execution
Opt-in	Automatic routing enabled by selected users
Default enabled	Automatic routing becomes default
Adaptive	Historical performance influences ranking

Shadow Mode is especially important: it allows comparing the router's decisions against the models currently in use, without changing agent behavior.

23. Future Adaptive Learning
The first version must not depend on continuous training or reinforcement learning.

However, the architecture must allow for future evolution.

Nexus may use execution data to build a performance matrix by model, domain, complexity, and reasoning.
Model performance matrix
Illustrative task success ratesModel	Chat	Coding	Tools	Writing	Reasoning
Local Small	95%	58%	61%	88%	45%
Local Large	97%	85%	82%	91%	78%
Economy	97%	81%	91%	94%	76%
Advanced	98%	96%	95%	97%	94%
Premium	99%	98%	96%	98%	98%

Future metrics must be based on validated task outcomes and sufficient sample sizes.
The system may evolve toward contextual bandits, Thompson Sampling, or classifiers trained on its own data.

Exploration of new models must occur within the limits of quality, privacy, and budget.

The absence of user complaints must not be automatically considered task success.

24. Non-Goals — Version 1
To avoid overengineering, the first version must not include mandatory model training, a GPU dedicated to the classifier, a mandatory LiteLLM dependency, evaluation by another LLM on every response, simultaneous execution of multiple models for each request, replacement of the existing provider layer, or mandatory storage of the full history for classification.

These capabilities may be evaluated in the future, if the data show a need.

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
The following decisions must guide the developer during implementation:

Reuse before creating. Leverage the existing infrastructure for providers, agents, sessions, authentication, and telemetry.

CPU-first classification. The classifier must be small, fast, local, and independent of the availability of generative models.

Context minimization. Do not send the entire context to the classifier unnecessarily.

Capability-first selection. Eliminate unsuitable models before considering cost.

User control. Allow the user to override the automatic selection of model, policy, and reasoning.

Task affinity. Preserve continuity during a task and during tool loops.

Cost-aware execution. Consider the total expected cost, not just the price per token.

Privacy by enforcement. Apply Local only as a mandatory constraint in the backend.

Graceful degradation. Nexus must keep working even when the classifier is unavailable.

Measurable improvement. Every evolution of the router must be guided by quality, cost, and reliability metrics.

27. Assumptions and Validation Required
This specification was written considering Nexus as a multi-provider platform that already has its own model-abstraction layer.

I did not inspect Nexus's current source code. Therefore, the module names, endpoints, TypeScript interfaces, and database entities are architectural proposals, not references to existing components.

The Tamarillo model, its license, the ONNX artifacts, the thresholds, the reasoning-specific parameters, and the performance targets must be validated by the developer before the final implementation.

The most important architectural decision, in my view, is not to make the classifier directly responsible for model selection.

The classifier evaluates. The Policy Engine sets the rules. The Model Selector decides. The Provider Adapter executes. The user keeps control.

This separation will allow Nexus to replace the classifier, add providers, improve the selection algorithms, and evolve toward adaptive routing without having to change the agent architecture.