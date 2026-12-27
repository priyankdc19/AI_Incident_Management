"""Assemble the six agents and the report step into the workflow's `Agents`."""

from dataclasses import replace
from datetime import timedelta

from langchain_core.language_models import BaseChatModel

from incidentpilot.agents.approval import ApprovalStep
from incidentpilot.agents.diagnosis import DiagnosisAgent
from incidentpilot.agents.execution import ExecutionAgent
from incidentpilot.agents.investigation import InvestigationAgent
from incidentpilot.agents.knowledge import KnowledgeAgent
from incidentpilot.agents.remediation import RemediationAgent
from incidentpilot.agents.report import report
from incidentpilot.agents.structured import model_name
from incidentpilot.agents.tools import McpTools
from incidentpilot.agents.triage import TriageAgent
from incidentpilot.agents.verification import VerificationAgent
from incidentpilot.harness.approvals import Approvals, Clock, utc_now
from incidentpilot.harness.audit import AuditLog
from incidentpilot.harness.limits import Limits
from incidentpilot.harness.policy import CallPolicy
from incidentpilot.knowledge.retrieve import Retriever
from incidentpilot.workflow.graph import Agents
from incidentpilot.workflow.settings import WorkflowSettings


def build_agents(
    model: BaseChatModel,
    tools: McpTools,
    retriever: Retriever,
    settings: WorkflowSettings,
    audit: AuditLog,
    approvals: Approvals,
    clock: Clock = utc_now,
) -> Agents:
    policy = CallPolicy.from_settings(settings)
    return Agents(
        triage=TriageAgent(model),
        investigate=InvestigationAgent(
            model,
            tools,
            audit,
            rounds_total=settings.max_investigation_loops + 1,
            max_turns=settings.investigation_max_turns,
            max_tool_calls=settings.investigation_max_tool_calls,
            policy=policy,
            limits=Limits.from_settings(settings),
        ),
        retrieve_knowledge=KnowledgeAgent(retriever, model_name(model)),
        diagnose=DiagnosisAgent(model, settings.max_investigation_loops),
        propose_remediation=RemediationAgent(model, tools, audit, policy),
        approval=ApprovalStep(
            approvals,
            audit,
            clock,
            timedelta(minutes=settings.approval_ttl_minutes),
            settings.eval_auto_approve,
        ),
        execute=ExecutionAgent(
            tools,
            audit,
            approvals,
            clock,
            settings.approval_signing_key.get_secret_value(),
            replace(policy, timeout_s=settings.harness_execute_timeout_s),
        ),
        verify=VerificationAgent(model, tools, audit, policy),
        report=report,
    )
