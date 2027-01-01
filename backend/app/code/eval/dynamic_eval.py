"""
Dynamic Code Evaluator - Execution-based evaluation.

Tier B evaluation that runs tests and commands.
Inspired by RepoExec's execution framework.
"""

import os
import asyncio
import logging
from typing import List, Dict, Any, Optional
from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum

from app.code.execution import execution_is_allowed, resolve_execution_profile

logger = logging.getLogger(__name__)

# Default timeout for command execution (seconds)
DEFAULT_TIMEOUT = 60


class ExecutionStatus(str, Enum):
    """Status of dynamic execution."""
    SUCCESS = "success"
    FAILED = "failed"
    TIMEOUT = "timeout"
    SKIPPED = "skipped"
    ERROR = "error"


@dataclass
class CommandResult:
    """Result of a single command execution."""
    command: str
    status: ExecutionStatus
    exit_code: Optional[int]
    stdout: str
    stderr: str
    duration_ms: int
    
    def to_dict(self) -> Dict[str, Any]:
        return {
            "command": self.command,
            "status": self.status.value,
            "exit_code": self.exit_code,
            "stdout": self.stdout[:5000] if self.stdout else "",  # Limit output
            "stderr": self.stderr[:5000] if self.stderr else "",
            "duration_ms": self.duration_ms,
        }


@dataclass
class DynamicEvalResult:
    """Result of dynamic evaluation."""
    status: ExecutionStatus
    tests_found: bool
    tests_passed: int
    tests_failed: int
    tests_skipped: int
    commands: List[CommandResult] = field(default_factory=list)
    summary: str = ""
    
    def to_dict(self) -> Dict[str, Any]:
        return {
            "status": self.status.value,
            "tests_found": self.tests_found,
            "tests_passed": self.tests_passed,
            "tests_failed": self.tests_failed,
            "tests_skipped": self.tests_skipped,
            "commands": [c.to_dict() for c in self.commands],
            "summary": self.summary,
        }


class DynamicEvaluator:
    """
    Dynamic code evaluator using the shared isolated runtime.
    
    Features:
    - Test discovery and execution
    - Custom command execution
    - Timeout handling
    - Output capture
    """
    
    def __init__(self, timeout: int = DEFAULT_TIMEOUT):
        """
        Initialize evaluator.
        
        Args:
            timeout: Default timeout in seconds
        """
        self.timeout = timeout
    
    async def _run_command(
        self,
        command: str,
        pool,
        sandbox_id: str,
        timeout: Optional[int] = None,
        env: Optional[Dict[str, str]] = None,
    ) -> CommandResult:
        """
        Run a command and capture output.
        
        Args:
            command: Command to run
            cwd: Working directory
            timeout: Timeout in seconds
            env: Environment variables
            
        Returns:
            CommandResult with output and status
        """
        timeout = timeout or self.timeout
        start_time = datetime.utcnow()
        
        try:
            sandbox_result = await pool.execute(
                sandbox_id,
                command,
                timeout=timeout,
                env={"PYTHONUNBUFFERED": "1", **(env or {})},
            )
            
            end_time = datetime.utcnow()
            duration_ms = int((end_time - start_time).total_seconds() * 1000)
            
            status = (
                ExecutionStatus.TIMEOUT
                if sandbox_result.timed_out
                else ExecutionStatus.SUCCESS
                if sandbox_result.success
                else ExecutionStatus.FAILED
            )
            
            return CommandResult(
                command=command,
                status=status,
                exit_code=sandbox_result.exit_code,
                stdout=sandbox_result.stdout,
                stderr=sandbox_result.stderr,
                duration_ms=sandbox_result.duration_ms,
            )
            
        except Exception as e:
            end_time = datetime.utcnow()
            duration_ms = int((end_time - start_time).total_seconds() * 1000)
            
            return CommandResult(
                command=command,
                status=ExecutionStatus.ERROR,
                exit_code=None,
                stdout="",
                stderr=str(e),
                duration_ms=duration_ms,
            )
    
    def _detect_test_framework(self, repo_path: str) -> Optional[str]:
        """
        Detect test framework in repository.
        
        Returns:
            Test command or None if no tests found
        """
        # Check for Python tests
        if os.path.exists(os.path.join(repo_path, "tests")) or \
           os.path.exists(os.path.join(repo_path, "test")):
            return "python -m pytest --tb=short -q"
        
        # Check for Node.js tests
        package_json = os.path.join(repo_path, "package.json")
        if os.path.exists(package_json):
            try:
                import json
                with open(package_json) as f:
                    pkg = json.load(f)
                if "scripts" in pkg and "test" in pkg["scripts"]:
                    return "npm test"
            except Exception:
                pass
        
        # Check for Go tests
        if any(f.endswith("_test.go") for f in os.listdir(repo_path) if os.path.isfile(os.path.join(repo_path, f))):
            return "go test ./..."
        
        return None
    
    def _parse_pytest_output(self, stdout: str, stderr: str) -> Dict[str, int]:
        """Parse pytest output for test counts."""
        import re
        
        counts = {"passed": 0, "failed": 0, "skipped": 0}
        # Pytest -q omits the '=' border. Read the last summary only, since
        # parametrized test IDs and captured logs can also contain counts.
        for line in reversed((stdout + "\n" + stderr).splitlines()):
            line = re.sub(r"\x1b\[[0-9;]*m", "", line)
            summary = re.fullmatch(
                r"(no tests ran|\d+ [a-z -]+(?:, \d+ [a-z -]+)*)"
                r" in \d+(?:\.\d+)?s(?: \([\d:]+\))?",
                line.strip("= "),
            )
            if summary:
                for number, outcome in re.findall(r"(\d+) (\w+)", summary.group(1)):
                    if outcome in counts:
                        counts[outcome] = int(number)
                break
        return counts

    async def evaluate(
        self,
        repo_path: str,
        commands: Optional[List[str]] = None,
        run_tests: bool = True,
        timeout: Optional[int] = None,
    ) -> DynamicEvalResult:
        """
        Evaluate code dynamically.
        
        Args:
            repo_path: Path to repository
            commands: Custom commands to run
            run_tests: Whether to auto-detect and run tests
            timeout: Timeout per command
            
        Returns:
            DynamicEvalResult with execution results
        """
        if not os.path.isdir(repo_path):
            return DynamicEvalResult(
                status=ExecutionStatus.ERROR,
                tests_found=False,
                tests_passed=0,
                tests_failed=0,
                tests_skipped=0,
                summary=f"Repository path does not exist: {repo_path}",
            )
        if not execution_is_allowed():
            return DynamicEvalResult(
                status=ExecutionStatus.SKIPPED,
                tests_found=False,
                tests_passed=0,
                tests_failed=0,
                tests_skipped=0,
                summary="Dynamic evaluation requires the private compute node.",
            )
        
        command_results = []
        tests_found = False
        tests_passed = 0
        tests_failed = 0
        tests_skipped = 0
        
        from app.code.sandbox import get_sandbox_pool

        profile = await asyncio.to_thread(resolve_execution_profile, repo_path, "auto")
        pool = await get_sandbox_pool()
        sandbox_id = await pool.acquire(
            repo_path,
            env={"FAROS_EXECUTION_PROFILE": profile.name},
        )
        try:
            if commands:
                for cmd in commands:
                    result = await self._run_command(cmd, pool, sandbox_id, timeout)
                    command_results.append(result)

            if run_tests:
                test_cmd = self._detect_test_framework(repo_path)
                if test_cmd:
                    tests_found = True
                    result = await self._run_command(test_cmd, pool, sandbox_id, timeout)
                    command_results.append(result)
                    if "pytest" in test_cmd:
                        counts = self._parse_pytest_output(result.stdout, result.stderr)
                        tests_passed = counts["passed"]
                        tests_failed = counts["failed"]
                        tests_skipped = counts["skipped"]
                    elif result.status == ExecutionStatus.SUCCESS:
                        tests_passed = 1
        finally:
            await pool.release(sandbox_id)
        
        # Determine overall status
        if not command_results:
            overall_status = ExecutionStatus.SKIPPED
            summary = "No commands executed"
        elif any(r.status == ExecutionStatus.TIMEOUT for r in command_results):
            overall_status = ExecutionStatus.TIMEOUT
            summary = "One or more commands timed out"
        elif any(r.status == ExecutionStatus.ERROR for r in command_results):
            overall_status = ExecutionStatus.ERROR
            summary = "One or more commands had errors"
        elif all(r.status == ExecutionStatus.SUCCESS for r in command_results):
            overall_status = ExecutionStatus.SUCCESS
            summary = f"All {len(command_results)} commands succeeded"
        else:
            overall_status = ExecutionStatus.FAILED
            failed_count = sum(1 for r in command_results if r.status == ExecutionStatus.FAILED)
            summary = f"{failed_count} of {len(command_results)} commands failed"
        
        return DynamicEvalResult(
            status=overall_status,
            tests_found=tests_found,
            tests_passed=tests_passed,
            tests_failed=tests_failed,
            tests_skipped=tests_skipped,
            commands=command_results,
            summary=summary,
        )
    
    async def evaluate_in_sandbox(
        self,
        code: str,
        language: str = "python",
        test_code: Optional[str] = None,
        timeout: int = 30,
    ) -> DynamicEvalResult:
        """
        Evaluate code in a temporary sandbox.
        
        Creates a temp directory, writes code, and executes.
        
        Args:
            code: Code to evaluate
            language: Programming language
            test_code: Optional test code to run
            timeout: Timeout in seconds
            
        Returns:
            DynamicEvalResult
        """
        # Create temp directory
        temp_dir = tempfile.mkdtemp(prefix="code_eval_")
        
        try:
            if language == "python":
                # Write main code
                main_file = os.path.join(temp_dir, "main.py")
                with open(main_file, 'w') as f:
                    f.write(code)
                
                commands = []
                
                # Syntax check
                commands.append("python -m py_compile main.py")
                
                # Run if test code provided
                if test_code:
                    test_file = os.path.join(temp_dir, "test_main.py")
                    with open(test_file, 'w') as f:
                        f.write(test_code)
                    commands.append("python -m pytest test_main.py -v")
                
                return await self.evaluate(temp_dir, commands=commands, run_tests=False, timeout=timeout)
            
            else:
                return DynamicEvalResult(
                    status=ExecutionStatus.SKIPPED,
                    tests_found=False,
                    tests_passed=0,
                    tests_failed=0,
                    tests_skipped=0,
                    summary=f"Sandbox evaluation not supported for {language}",
                )
        
        finally:
            # Cleanup
            try:
                shutil.rmtree(temp_dir)
            except Exception:
                pass
