"""Interactive verification CLI for Baymax Phase 1.

Runs self-diagnostics:
1. Framework & Developer DNA Scan
2. Persona Conversation Test (Ollama)
3. Code Doctor Diagnosis Test (Ollama)
4. Healthcare '1 to 10' Test
5. Deactivation Protocol Test ('I am satisfied with my care')
"""

import sys
from pathlib import Path

# Add project root to sys.path
PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

from companion.brain import llm, memory
from companion.brain.graph import baymax_graph
from companion.scanner import dev_dna


def print_banner(text):
    print("\n" + "=" * 60)
    print(f" {text}")
    print("=" * 60)


def test_framework_scanner():
    print_banner("1. Testing Developer DNA & Framework Scanner")
    profile = dev_dna.scan_directory(PROJECT_ROOT)
    print(f"Discovered Languages : {profile.get('languages', [])}")
    print(f"Discovered Frameworks: {profile.get('frameworks', [])}")
    print(f"Discovered Tools     : {profile.get('tools', [])}")
    assert "Python" in profile.get("languages", []), "Python should be detected!"
    assert "PySide6" in profile.get("frameworks", []), "PySide6 should be detected!"
    print(">> Framework Scanner: PASSED")


def test_ollama_connectivity():
    print_banner("2. Testing Local Ollama Connectivity")
    if not llm.is_ollama_available():
        print("ERROR: Local Ollama daemon is not responding at http://localhost:11434")
        return False
    models = llm.get_available_local_models()
    print(f"Ollama Status: ONLINE")
    print(f"Installed Models: {', '.join(models)}")
    print(">> Ollama Connectivity: PASSED")
    return True


def test_conversational_persona():
    print_banner("3. Testing Baymax Conversational Persona")
    print("User: 'Hello Baymax! Who are you and how can you help me?'\n")
    state = {
        "user_message": "Hello Baymax! Who are you and how can you help me?",
        "task_type": "chat",
        "error_context": None,
        "fatigue_score": None,
        "satisfaction_status": "unsatisfied",
        "response": "",
        "deactivated": False,
    }
    result = baymax_graph.invoke(state)
    print(f"Baymax:\n{result['response']}\n")
    assert len(result["response"]) > 20, "Response should not be empty!"
    print(">> Conversational Persona: PASSED")


def test_code_doctor():
    print_banner("4. Testing Code Doctor Error Diagnosis")
    sample_error = """
    Traceback (most recent call last):
      File "app.py", line 12, in <module>
        from ui.avatar_window import AvatarWindow
    ImportError: cannot import name 'AvatarWindow' from 'ui.avatar_window'
    """
    print(f"Feeding Error Traceback:\n{sample_error}\n")
    state = {
        "user_message": "Baymax, what is wrong with this import?",
        "task_type": "code",
        "error_context": sample_error,
        "fatigue_score": None,
        "satisfaction_status": "unsatisfied",
        "response": "",
        "deactivated": False,
    }
    result = baymax_graph.invoke(state)
    print(f"Baymax (Code Doctor):\n{result['response']}\n")
    assert len(result["response"]) > 20
    print(">> Code Doctor: PASSED")


def test_healthcare_check():
    print_banner("5. Testing Healthcare '1 to 10' Fatigue Check")
    print("User: 'My eyes hurt and I have been debugging for 3 hours. My fatigue is an 8 out of 10.'\n")
    state = {
        "user_message": "My eyes hurt and I have been debugging for 3 hours. My fatigue is an 8 out of 10.",
        "task_type": "health",
        "error_context": None,
        "fatigue_score": 8,
        "satisfaction_status": "unsatisfied",
        "response": "",
        "deactivated": False,
    }
    result = baymax_graph.invoke(state)
    print(f"Baymax (Healthcare Companion):\n{result['response']}\n")
    assert len(result["response"]) > 20
    print(">> Healthcare Check: PASSED")


def test_deactivation_protocol():
    print_banner("6. Testing Deactivation Protocol ('I am satisfied with my care')")
    print("User: 'Thank you Baymax, I am satisfied with my care.'\n")
    state = {
        "user_message": "Thank you Baymax, I am satisfied with my care.",
        "task_type": "chat",
        "error_context": None,
        "fatigue_score": None,
        "satisfaction_status": "unsatisfied",
        "response": "",
        "deactivated": False,
    }
    result = baymax_graph.invoke(state)
    print(f"Baymax: {result['response']}")
    print(f"Deactivated Flag: {result.get('deactivated')}")
    assert result.get("deactivated") is True, "Baymax should be deactivated!"
    print(">> Deactivation Protocol: PASSED")


def main():
    print_banner("BAYMAX PHASE 1 VERIFICATION SUITE")
    test_framework_scanner()

    if not test_ollama_connectivity():
        sys.exit(1)

    test_conversational_persona()
    test_code_doctor()
    test_healthcare_check()
    test_deactivation_protocol()

    print_banner("ALL PHASE 1 CHECKS PASSED! BAYMAX'S BRAIN IS FULLY OPERATIONAL.")


if __name__ == "__main__":
    main()
