import json
data = json.load(open('Models/versions.json'))
print(json.dumps(data, indent=2))