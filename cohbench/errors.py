"""Errors shared by endpoint clients and runner policies."""


class PolicyError(RuntimeError):
    """The policy raised, or returned something the runner cannot use."""


class EndpointError(PolicyError):
    """The endpoint failed before a closed-choice answer was available."""


class DeadlineExceeded(EndpointError):
    """The absolute judgement deadline arrived before completion."""


class Unjudgeable(EndpointError):
    """The endpoint worked, but its model gave no usable answer for this input
    (a refusal, an answer cut off, an answer outside the options). The input's
    text can cause it, so an agent's message can: the runner leaves that output
    unjudged and goes on (F6), where any other endpoint failure is a rerun."""
