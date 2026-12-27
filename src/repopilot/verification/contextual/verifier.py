"""Additional evidence and bounded review for the contextual verifier."""

from repopilot.exceptions import RunStopped

from ..engine import Verifier
from . import proofs, requirements
from .assessment import acceptance, compare
from .controller import Controller


class ContextualVerifier(Verifier):
    compare = staticmethod(compare)

    def __init__(self):
        self.controller = Controller()

    def accept(self, loop, current):
        return acceptance(
            loop.base_check, current, loop.config, loop.outcome.base_sha, loop.issue_text
        )

    async def initialize(self, loop):
        await self.controller.initialize(loop)

    def export(self, loop):
        self.controller.export(loop)

    def duplicate_reason(self, loop):
        if self.controller.duplicate(loop):
            return "verification_duplicate: unchanged evidence"
        return None

    @property
    def repair(self):
        return self.controller.repair

    @repair.setter
    def repair(self, value):
        self.controller.repair = value

    @property
    def review_reason(self):
        return self.controller.review_reason

    def repair_instruction(self):
        if not self.repair:
            return ""
        return (
            "Use replace_example once. Preserve the entire script below and its exact "
            "expected_error. Append one direct assert operation(input) == literal "
            "per missing case using an independent expected value. Missing inputs "
            + repr(self.controller.missing)
            + "\n"
            + self.repair.script
        )

    def validate_calls(self, calls):
        if self.repair and (
            len(calls) != 1
            or calls[0].tool_name != "replace_example"
            or not proofs.strengthened(self.repair, calls[0].arguments, self.controller.missing)
        ):
            raise RunStopped("verification_inconclusive: invalid evidence repair")

    async def inspect(self, loop, fresh, observation, context, log):
        evidence = await requirements.assess(loop, fresh, observation.symptom, loop.last_check)
        loop.tracer.record_event(
            "case_evidence",
            state=loop.fsm.current_state,
            data={**evidence, "case": loop.example.key, "candidate": loop.candidate.key},
        )
        if observation.tests and observation.symptom and not evidence["complete"]:
            observation.tests = False
            if not observation.pending:
                loop.check_status = "inconclusive"
            observation.output += f"\nMissing independent evidence: {evidence}"
        snippets = {}
        if (
            context == "patch_complete"
            and not observation.passed
            and not observation.pending
            and observation.symptom
            and loop.last_check.failures
        ):
            snippets = await proofs.assertions(fresh, loop.last_check.failures, log)
        return self.controller.capture(
            loop,
            passed=observation.passed,
            symptom=observation.symptom,
            evidence=evidence,
            syntax=observation.syntax,
            lint={**observation.lint, **({"missing": False} if observation.lint_missing else {})},
            suite=observation.suite,
            snippets=snippets,
        )

    async def finish(self, loop, observation, record, context, feedback):
        decision = await self.controller.resolve(loop, record, context)
        passed = observation.passed
        if context == "patch_complete":
            loop.check_status = decision.verdict
            if decision.action == "complete" and not passed:
                passed = True
                loop.checkpoints.assess(
                    loop.candidate,
                    decision.verdict,
                    observation.symptom,
                    True,
                    loop.last_check.executed,
                )
                feedback = "Verified with an independent clean confirmation."
            elif decision.action != "complete":
                passed = False
                if decision.action == "review_required":
                    feedback = "Maintainer review required. All original failures remain open."
        return passed, feedback
