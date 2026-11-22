extension StatusStore {
    /// The state the icon and the menu header show, from what the store holds now.
    public var menuState: MenuState {
        MenuStateRule.evaluate(MenuStateInput(
            availability: availability, agentFile: agentFile, agent: agent, watchdog: watchdog,
            wm: wm, ctlRunning: ctlRunning, lastOwnerAction: lastOwnerAction,
            fileMissingSince: agentFileMissingSince, app: AppIdentity.version, now: now()
        ))
    }
}
