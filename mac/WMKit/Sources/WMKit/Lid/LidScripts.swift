/// The two privileged commands, compiled in; nothing is ever interpolated into them.
public enum LidScripts {
    public static let disableSleep = """
        do shell script "/usr/bin/pmset disablesleep 1" with prompt "Tether wants to keep this Mac awake with the lid closed." with administrator privileges
        """

    public static let enableSleep = """
        do shell script "/usr/bin/pmset disablesleep 0" with prompt "Tether wants to let this Mac sleep with the lid closed again." with administrator privileges
        """
}
