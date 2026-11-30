import sys
from pathlib import Path
sys.path.append(str(Path(__file__).parent))
import ingest

def test_tolerant_json():
    # 1. Trailing comma in array and object
    raw = '''{
        "topics": ["business",],
        "summary": "This is a summary",
    }'''
    res = ingest.tolerant_json_parse(raw)
    assert res["topics"] == ["business"]
    assert res["summary"] == "This is a summary"
    
    # 2. Markdown code fences
    raw2 = '''Here is your json:
```json
{ "a": 1, "b": 2, }
```
Some extra text.'''
    res2 = ingest.tolerant_json_parse(raw2)
    assert res2["a"] == 1
    assert res2["b"] == 2
    
    # 3. Outer brace extraction
    raw3 = 'blah blah { "x": [1, 2, 3,] } blah blah'
    res3 = ingest.tolerant_json_parse(raw3)
    assert res3["x"] == [1, 2, 3]

    print("All tests passed!")

if __name__ == "__main__":
    test_tolerant_json()
