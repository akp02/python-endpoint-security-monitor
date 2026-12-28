import json

import pytest

from tests.deploy.conftest import KEY, ROOT, powershell, squeeze

# Without Add-Type the real System.Windows.Forms is never loaded, so the real clipboard is out of reach.
STAND_INS = """
Add-Type -TypeDefinition @'
using System; using System.Collections.Generic; using System.IO;
namespace Windows.Forms {
    public class DataObject {
        public List<string> Lines = new List<string>();
        public void SetText(string text) { Lines.Add("text=" + text); }
        public void SetData(string format, object data) {
            Lines.Add(format + "=" + BitConverter.ToString(((MemoryStream)data).ToArray()));
        }
    }
    public class Clipboard {
        public static void SetDataObject(DataObject data, bool stay, int times, int wait) {
            data.Lines.Add("stay=" + stay);
            File.WriteAllLines(Environment.GetEnvironmentVariable("STAND_IN_CLIPBOARD"), data.Lines);
        }
    }
}
'@
function Add-Type { }
"""


def copy_key(tmp_path, key_file):
    clipboard = tmp_path / "clipboard.txt"
    (tmp_path / "stand-ins.ps1").write_text(STAND_INS)
    script = ROOT / "scripts" / "copy-agent-key.ps1"
    result = powershell("-Command", f". '{tmp_path}\\stand-ins.ps1'; & '{script}' -AgentKeyFile '{key_file}'",
                        STAND_IN_CLIPBOARD=str(clipboard))
    return result, clipboard.read_text().splitlines() if clipboard.exists() else None


def test_copies_the_key_without_printing_it(tmp_path, key_file):
    result, clipboard = copy_key(tmp_path, key_file)
    assert result.returncode == 0, result.stderr
    has_key = clipboard[0] == f"text={KEY}"
    assert has_key
    assert clipboard[1:] == ["CanIncludeInClipboardHistory=00-00-00-00",
                             "CanUploadToCloudClipboard=00-00-00-00", "stay=True"]
    assert "install-agent.ps1" in result.stdout


@pytest.mark.parametrize("content, message", [
    (None, "not found"),
    ("{ " + KEY, "not valid JSON"),
    ("{}", "no agent key in the expected format"),
    (json.dumps({"dev": {"apiKey": KEY + "x"}}), "no agent key in the expected format"),
    (json.dumps({"dev": {"apiKey": KEY + "\n"}}), "no agent key in the expected format"),
])
def test_bad_key_file(tmp_path, content, message):
    path = tmp_path / "bad.json"
    if content is not None:
        path.write_text(content)
    result, clipboard = copy_key(tmp_path, path)
    assert result.returncode != 0 and clipboard is None
    assert squeeze(message) in squeeze(result.stderr)
