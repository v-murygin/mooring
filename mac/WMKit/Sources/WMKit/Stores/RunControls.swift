extension RunProgress {
    /// Show Output is offered once a run ended, unless nothing ran: a refusal has no output.
    public var offersOutput: Bool {
        guard let end else { return false }
        return end != .refused
    }
}

extension ActionRunner {
    /// Stop is offered on the row whose own run is on its way, when that run can be stopped.
    public func offersStop(for key: RunKey) -> Bool {
        running == key && canStop
    }
}
