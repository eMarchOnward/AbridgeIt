using System;
using System.Diagnostics;
using System.Windows.Forms;

class Program {
    static void Main() {
        try {
            var info = new ProcessStartInfo {
                // Replace with exact path from `where.exe uv` if needed
                FileName = @"C:\Users\ebone\.local\bin\uv.exe", 
                Arguments = @"run --project ""C:\Users\ebone\scripts\AbridgeIt"" pythonw -m abridgeit",
                WorkingDirectory = @"C:\Users\ebone\scripts\AbridgeIt",
                UseShellExecute = false,
                CreateNoWindow = true
            };
            Process.Start(info);
        } catch (Exception ex) {
            MessageBox.Show("Failed to launch: " + ex.Message, "AbridgeIt Launcher Error");
        }
    }
}
