/// How often the app reads what. Visible means the menu or Settings is open.
public enum RefreshCadence {
    /// `status.json` older than this while its pid runs is stale.
    public static let staleAfterSeconds = 30
    /// The setup card's re-scan while it waits on the owner to do something outside the app.
    public static let toolsRescan: Duration = .seconds(5)

    /// The state files, on top of the directory watch: needed for staleness and notices.
    public static func files(visible: Bool) -> Duration {
        visible ? .seconds(5) : .seconds(30)
    }

    public static func wmStatus(visible: Bool) -> Duration {
        visible ? .seconds(10) : .seconds(60)
    }
}
