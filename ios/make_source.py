"""Write the SideStore source (JSON) that describes one release of the iPhone app.

    python3 ios/make_source.py <version> <build> <path to .ipa> <owner/repo> <release tag> > sidestore.json
"""

import json
import os
import sys
from datetime import datetime, timezone


def source(version: str, build: str, size: int, repo: str, tag: str) -> dict:
    icon = f"https://raw.githubusercontent.com/{repo}/{tag}/ios/DivideWise/Assets.xcassets/AppIcon.appiconset/icon.png"
    return {
        "name": "DivideWise",
        "identifier": "com.felipeacunago.dividewise.source",
        "apps": [
            {
                "name": "DivideWise",
                "bundleIdentifier": "com.felipeacunago.dividewise",
                "developerName": "DivideWise",
                "localizedDescription": "Gastos compartidos con amigos.",
                "iconURL": icon,
                "tintColor": "#0f766e",
                "category": "utilities",
                # The app uses no special entitlements and asks for no privacy permissions.
                "appPermissions": {"entitlements": [], "privacy": {}},
                "versions": [
                    {
                        "version": version,
                        "buildVersion": build,
                        "date": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                        "downloadURL": f"https://github.com/{repo}/releases/download/{tag}/DivideWise.ipa",
                        "size": size,
                        "minOSVersion": "17.0",
                    }
                ],
            }
        ],
    }


if __name__ == "__main__":
    version, build, ipa, repo, tag = sys.argv[1:]
    json.dump(source(version, build, os.path.getsize(ipa), repo, tag), sys.stdout, indent=2, ensure_ascii=False)
