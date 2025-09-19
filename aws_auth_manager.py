#!/usr/bin/env python3
"""
AWS Authentication Manager
A self-contained, reusable module for AWS profile management and authentication.

Based on the SSM tunnel PowerShell authentication pattern.
Can be imported and used in any Python program requiring AWS authentication.

Author: Based on ssmtunnel.ps1 pattern by Michael Brown - mb@resolvetech.com
License: MIT License

Usage:
    from aws_auth_manager import AWSAuthManager
    
    auth = AWSAuthManager()
    profile = auth.authenticate()
    if profile:
        # Use the authenticated profile
        pass
"""

import os
import json
import subprocess
import sys
import configparser
import logging
from pathlib import Path
from typing import List, Dict, Optional, Tuple, Callable, Any
from datetime import datetime, timedelta
from dataclasses import dataclass
from enum import Enum

# Configure module logger
logger = logging.getLogger(__name__)


class AuthStatus(Enum):
    """Authentication status enumeration"""
    SUCCESS = "success"
    EXPIRED = "expired"
    NOT_FOUND = "not_found"
    ERROR = "error"
    TIMEOUT = "timeout"
    CANCELLED = "cancelled"


@dataclass
class ProfileInfo:
    """Profile information container"""
    name: str
    sso_url: Optional[str] = None
    region: Optional[str] = None
    account_id: Optional[str] = None
    role_name: Optional[str] = None
    last_used: Optional[datetime] = None
    is_sso: bool = False


@dataclass
class AuthResult:
    """Authentication result container"""
    status: AuthStatus
    profile: Optional[str] = None
    message: str = ""
    profile_info: Optional[ProfileInfo] = None


class AWSAuthManager:
    """
    Self-contained AWS authentication manager.
    
    Provides multi-profile AWS authentication with SSO support.
    Can be used in any Python program requiring AWS credentials.
    """
    
    def __init__(self, 
                 app_name: str = "aws_auth_manager",
                 history_size: int = 10,
                 sso_timeout: int = 300,
                 credential_test_timeout: int = 10,
                 logger_instance: Optional[logging.Logger] = None):
        """
        Initialize the AWS Authentication Manager.
        
        Args:
            app_name: Application name for history storage
            history_size: Number of profiles to keep in history
            sso_timeout: SSO login timeout in seconds
            credential_test_timeout: Credential test timeout in seconds
            logger_instance: Optional logger instance to use
        """
        self.app_name = app_name
        self.history_size = history_size
        self.sso_timeout = sso_timeout
        self.credential_test_timeout = credential_test_timeout
        
        # Set up logging
        if logger_instance:
            self.logger = logger_instance
        else:
            self.logger = logger
            
        # Set up file paths
        self.aws_dir = Path.home() / '.aws'
        self.config_file = self.aws_dir / 'config'
        self.credentials_file = self.aws_dir / 'credentials'
        self.history_dir = Path.home() / f'.{app_name}'
        self.history_file = self.history_dir / 'profile_history.json'
        
        # Ensure directories exist
        self._ensure_directories()
        
        # Cache for profile information
        self._profile_cache: Dict[str, ProfileInfo] = {}
        self._cache_expires = None
        
    def _ensure_directories(self):
        """Ensure required directories exist"""
        self.history_dir.mkdir(exist_ok=True)
        
    def check_aws_cli(self) -> bool:
        """Check if AWS CLI is available"""
        try:
            result = subprocess.run(
                ['aws', '--version'], 
                capture_output=True, 
                text=True,
                timeout=5
            )
            return result.returncode == 0
        except (FileNotFoundError, subprocess.TimeoutExpired):
            return False
    
    def get_profiles(self, force_refresh: bool = False) -> List[ProfileInfo]:
        """
        Get list of AWS profiles with detailed information.
        
        Args:
            force_refresh: Force refresh of profile cache
            
        Returns:
            List of ProfileInfo objects
        """
        if not force_refresh and self._profile_cache and self._cache_expires:
            if datetime.now() < self._cache_expires:
                return list(self._profile_cache.values())
        
        profiles = []
        
        if not self.config_file.exists():
            self.logger.warning(f"AWS config file not found at {self.config_file}")
            return profiles
            
        config = configparser.ConfigParser()
        config.read(self.config_file)
        
        for section in config.sections():
            if section.startswith('profile '):
                profile_name = section.replace('profile ', '')
            elif section != 'default':
                profile_name = section
            else:
                profile_name = 'default'
                
            profile_info = ProfileInfo(
                name=profile_name,
                sso_url=config[section].get('sso_start_url'),
                region=config[section].get('region'),
                account_id=config[section].get('sso_account_id'),
                role_name=config[section].get('sso_role_name'),
                is_sso=bool(config[section].get('sso_start_url'))
            )
            
            profiles.append(profile_info)
            self._profile_cache[profile_name] = profile_info
        
        # Set cache expiration (5 minutes)
        self._cache_expires = datetime.now() + timedelta(minutes=5)
        
        return profiles
    
    def get_profile_groups(self) -> Dict[str, List[ProfileInfo]]:
        """
        Group profiles by SSO URL.
        
        Returns:
            Dictionary with 'sso_groups' and 'non_sso_profiles' keys
        """
        profiles = self.get_profiles()
        sso_groups = {}
        non_sso_profiles = []
        
        for profile in profiles:
            if profile.sso_url:
                if profile.sso_url not in sso_groups:
                    sso_groups[profile.sso_url] = []
                sso_groups[profile.sso_url].append(profile)
            else:
                non_sso_profiles.append(profile)
        
        return {
            'sso_groups': sso_groups,
            'non_sso_profiles': non_sso_profiles
        }
    
    def test_profile_credentials(self, profile_name: str) -> Tuple[AuthStatus, str]:
        """
        Test if profile credentials are valid.
        
        Args:
            profile_name: AWS profile name to test
            
        Returns:
            Tuple of (AuthStatus, message)
        """
        try:
            cmd = ['aws', 'sts', 'get-caller-identity', '--profile', profile_name]
            result = subprocess.run(
                cmd, 
                capture_output=True, 
                text=True, 
                timeout=self.credential_test_timeout
            )
            
            if result.returncode == 0:
                # Parse the response to get more info
                try:
                    response = json.loads(result.stdout)
                    account = response.get('Account', 'Unknown')
                    arn = response.get('Arn', 'Unknown')
                    return AuthStatus.SUCCESS, f"Valid - Account: {account}, ARN: {arn}"
                except json.JSONDecodeError:
                    return AuthStatus.SUCCESS, "Credentials valid"
            else:
                error_msg = result.stderr.strip()
                if "ExpiredToken" in error_msg or "expired" in error_msg:
                    return AuthStatus.EXPIRED, "Credentials expired"
                elif "could not be found" in error_msg:
                    return AuthStatus.NOT_FOUND, "Profile not found"
                else:
                    return AuthStatus.ERROR, f"Auth error: {error_msg}"
                    
        except subprocess.TimeoutExpired:
            return AuthStatus.TIMEOUT, "Request timeout"
        except Exception as e:
            return AuthStatus.ERROR, f"Unexpected error: {str(e)}"
    
    def attempt_sso_login(self, profile_name: str, interactive: bool = True) -> bool:
        """
        Attempt SSO login for profile.
        
        Args:
            profile_name: AWS profile name
            interactive: Whether to allow interactive prompts
            
        Returns:
            True if login successful, False otherwise
        """
        try:
            if interactive:
                self.logger.info(f"Attempting SSO login for profile '{profile_name}'...")
            
            cmd = ['aws', 'sso', 'login', '--profile', profile_name]
            result = subprocess.run(cmd, timeout=self.sso_timeout)
            return result.returncode == 0
            
        except subprocess.TimeoutExpired:
            if interactive:
                self.logger.error("SSO login timed out")
            return False
        except Exception as e:
            if interactive:
                self.logger.error(f"SSO login failed: {e}")
            return False
    
    def save_profile_history(self, profile_name: str, operation: str = "authentication"):
        """
        Save profile usage to history.
        
        Args:
            profile_name: Profile name to save
            operation: Operation type (for tracking purposes)
        """
        history = self.get_profile_history()
        
        # Remove existing entry for this profile
        history = [h for h in history if h.get('profile') != profile_name]
        
        # Add new entry
        new_entry = {
            'profile': profile_name,
            'operation': operation,
            'last_used': datetime.now().isoformat()
        }
        history.insert(0, new_entry)
        
        # Keep only recent entries
        history = history[:self.history_size]
        
        try:
            with open(self.history_file, 'w') as f:
                json.dump(history, f, indent=2)
        except Exception as e:
            self.logger.warning(f"Could not save profile history: {e}")
    
    def get_profile_history(self) -> List[Dict]:
        """Get profile usage history"""
        if not self.history_file.exists():
            return []
            
        try:
            with open(self.history_file, 'r') as f:
                return json.load(f)
        except Exception as e:
            self.logger.warning(f"Could not read profile history: {e}")
            return []
    
    def display_profiles(self, show_details: bool = False) -> List[ProfileInfo]:
        """
        Display available profiles in a formatted list.
        
        Args:
            show_details: Whether to show detailed profile information
            
        Returns:
            List of all profiles for selection
        """
        profile_data = self.get_profile_groups()
        all_profiles = []
        profile_index = 1
        
        print("\n--- Available AWS Profiles ---")
        
        # Show SSO groups first
        for sso_url, profiles in profile_data['sso_groups'].items():
            print(f"  SSO: {sso_url}")
            for profile in profiles:
                if show_details:
                    details = f" (Account: {profile.account_id or 'Unknown'}, Role: {profile.role_name or 'Unknown'})"
                else:
                    details = ""
                print(f"    {profile_index}. {profile.name}{details}")
                all_profiles.append(profile)
                profile_index += 1
            print()
        
        # Show non-SSO profiles
        if profile_data['non_sso_profiles']:
            print("  Non-SSO Profiles:")
            for profile in profile_data['non_sso_profiles']:
                if show_details:
                    details = f" (Region: {profile.region or 'Unknown'})"
                else:
                    details = ""
                print(f"    {profile_index}. {profile.name}{details}")
                all_profiles.append(profile)
                profile_index += 1
            print()
            
        return all_profiles
    
    def display_recent_profiles(self, max_count: int = 3):
        """Display recent profiles"""
        history = self.get_profile_history()
        if history:
            print("  Recent profiles:")
            for i, entry in enumerate(history[:max_count], 1):
                last_used = entry['last_used'][:10] if 'last_used' in entry else 'Unknown'
                print(f"    R{i}. {entry['profile']} (last used: {last_used})")
            print()
    
    def authenticate_interactive(self, 
                                allow_sso: bool = True,
                                show_details: bool = False,
                                custom_prompt: Optional[str] = None) -> AuthResult:
        """
        Interactive authentication with profile selection.
        
        Args:
            allow_sso: Whether to allow SSO login attempts
            show_details: Whether to show detailed profile information
            custom_prompt: Custom prompt text
            
        Returns:
            AuthResult object
        """
        if not self.check_aws_cli():
            return AuthResult(
                status=AuthStatus.ERROR,
                message="AWS CLI is not installed or not in PATH"
            )
        
        profiles = self.display_profiles(show_details)
        
        if not profiles:
            return AuthResult(
                status=AuthStatus.NOT_FOUND,
                message="No AWS profiles found. Please configure AWS profiles first."
            )
        
        # Show recent profiles
        self.display_recent_profiles()
        
        # Add management options
        next_option = len(profiles) + 1
        print(f"  {next_option}. Configure new SSO profile")
        print(f"  {next_option + 1}. Test profile credentials")
        print(f"  {next_option + 2}. Exit")
        
        prompt_text = custom_prompt or "Select profile number, enter profile name, or choose action: "
        
        while True:
            try:
                selection = input(f"\n{prompt_text}").strip()
            except (KeyboardInterrupt, EOFError):
                return AuthResult(
                    status=AuthStatus.CANCELLED,
                    message="Authentication cancelled by user"
                )
            
            # Check if it's a number
            if selection.isdigit():
                selected_index = int(selection) - 1
                if 0 <= selected_index < len(profiles):
                    selected_profile = profiles[selected_index]
                    break
                elif selected_index == len(profiles):  # Configure new SSO
                    print("Launching AWS SSO configuration...")
                    try:
                        subprocess.run(['aws', 'configure', 'sso'])
                        print("Please re-run authentication to use the new profile.")
                        return AuthResult(
                            status=AuthStatus.CANCELLED,
                            message="Profile configuration initiated"
                        )
                    except Exception as e:
                        print(f"Failed to launch AWS configuration: {e}")
                    continue
                elif selected_index == len(profiles) + 1:  # Test credentials
                    test_profile = input("Enter profile name to test: ").strip()
                    if test_profile:
                        status, msg = self.test_profile_credentials(test_profile)
                        status_text = "✓ VALID" if status == AuthStatus.SUCCESS else "✗ INVALID"
                        print(f"Profile '{test_profile}': {status_text} - {msg}")
                    continue
                elif selected_index == len(profiles) + 2:  # Exit
                    return AuthResult(
                        status=AuthStatus.CANCELLED,
                        message="Authentication cancelled by user"
                    )
                else:
                    print("Invalid selection.")
                    continue
            
            # Check if it's a recent profile (R1, R2, R3)
            elif selection.upper().startswith('R') and len(selection) == 2:
                try:
                    recent_index = int(selection[1]) - 1
                    history = self.get_profile_history()
                    if 0 <= recent_index < min(3, len(history)):
                        profile_name = history[recent_index]['profile']
                        # Find the profile info
                        selected_profile = next(
                            (p for p in profiles if p.name == profile_name), 
                            None
                        )
                        if selected_profile:
                            break
                        else:
                            print(f"Recent profile '{profile_name}' not found in current profiles.")
                            continue
                except ValueError:
                    pass
                print("Invalid recent profile selection.")
                continue
            
            # Direct profile name
            else:
                profile_names = [p.name for p in profiles]
                if selection in profile_names:
                    selected_profile = next(p for p in profiles if p.name == selection)
                    break
                else:
                    print("Invalid selection. Please try again.")
                    continue
        
        # Test selected profile and handle authentication
        return self._handle_profile_authentication(selected_profile, allow_sso)
    
    def authenticate_profile(self, 
                           profile_name: str, 
                           allow_sso: bool = True,
                           auto_login: bool = False) -> AuthResult:
        """
        Authenticate a specific profile.
        
        Args:
            profile_name: AWS profile name
            allow_sso: Whether to allow SSO login attempts
            auto_login: Whether to automatically attempt SSO login if credentials are expired
            
        Returns:
            AuthResult object
        """
        if not self.check_aws_cli():
            return AuthResult(
                status=AuthStatus.ERROR,
                message="AWS CLI is not installed or not in PATH"
            )
        
        profiles = self.get_profiles()
        profile_info = next((p for p in profiles if p.name == profile_name), None)
        
        if not profile_info:
            return AuthResult(
                status=AuthStatus.NOT_FOUND,
                message=f"Profile '{profile_name}' not found in AWS configuration"
            )
        
        return self._handle_profile_authentication(profile_info, allow_sso, auto_login)
    
    def _handle_profile_authentication(self, 
                                     profile_info: ProfileInfo, 
                                     allow_sso: bool = True,
                                     auto_login: bool = False) -> AuthResult:
        """Handle the authentication process for a specific profile"""
        print(f"\nUsing profile: {profile_info.name}")
        
        # Test credentials
        status, msg = self.test_profile_credentials(profile_info.name)
        
        if status == AuthStatus.SUCCESS:
            print(f"Profile credentials: {msg}")
            self.save_profile_history(profile_info.name)
            return AuthResult(
                status=AuthStatus.SUCCESS,
                profile=profile_info.name,
                message=msg,
                profile_info=profile_info
            )
        
        # Handle credential issues
        print(f"Profile credentials: {msg}")
        
        if status in [AuthStatus.EXPIRED, AuthStatus.NOT_FOUND] and allow_sso and profile_info.is_sso:
            should_login = auto_login
            if not auto_login:
                try:
                    sso_choice = input(f"Attempt SSO login for profile '{profile_info.name}'? (y/n) [y]: ").strip().lower()
                    should_login = sso_choice != 'n'
                except (KeyboardInterrupt, EOFError):
                    return AuthResult(
                        status=AuthStatus.CANCELLED,
                        message="Authentication cancelled by user"
                    )
            
            if should_login:
                if self.attempt_sso_login(profile_info.name):
                    print("SSO login successful!")
                    # Re-test credentials
                    retest_status, retest_msg = self.test_profile_credentials(profile_info.name)
                    if retest_status == AuthStatus.SUCCESS:
                        self.save_profile_history(profile_info.name)
                        return AuthResult(
                            status=AuthStatus.SUCCESS,
                            profile=profile_info.name,
                            message=retest_msg,
                            profile_info=profile_info
                        )
                    else:
                        return AuthResult(
                            status=retest_status,
                            message=f"SSO login completed but credentials still invalid: {retest_msg}"
                        )
                else:
                    return AuthResult(
                        status=AuthStatus.ERROR,
                        message="SSO login failed"
                    )
        elif not profile_info.is_sso:
            print("Consider refreshing your credentials manually.")
        
        return AuthResult(
            status=status,
            message=msg
        )
    
    def set_environment(self, profile_name: str):
        """Set AWS_PROFILE environment variable"""
        os.environ['AWS_PROFILE'] = profile_name
    
    def authenticate(self, 
                    profile_name: Optional[str] = None,
                    interactive: bool = True,
                    allow_sso: bool = True,
                    auto_login: bool = False,
                    show_details: bool = False) -> AuthResult:
        """
        Main authentication method - entry point for any application.
        
        Args:
            profile_name: Specific profile to authenticate (None for interactive selection)
            interactive: Whether to allow interactive prompts
            allow_sso: Whether to allow SSO login attempts
            auto_login: Whether to automatically attempt SSO login
            show_details: Whether to show detailed profile information
            
        Returns:
            AuthResult object
        """
        if profile_name:
            return self.authenticate_profile(profile_name, allow_sso, auto_login)
        elif interactive:
            return self.authenticate_interactive(allow_sso, show_details)
        else:
            return AuthResult(
                status=AuthStatus.ERROR,
                message="No profile specified and interactive mode disabled"
            )


# Convenience functions for simple usage
def authenticate(profile_name: Optional[str] = None, 
                app_name: str = "aws_app",
                logger_instance: Optional[logging.Logger] = None) -> Optional[str]:
    """
    Simple authentication function that returns profile name or None.
    
    Args:
        profile_name: Specific profile to use (None for interactive)
        app_name: Application name for history storage
        logger_instance: Optional logger instance
        
    Returns:
        Authenticated profile name or None
    """
    auth_manager = AWSAuthManager(app_name=app_name, logger_instance=logger_instance)
    result = auth_manager.authenticate(profile_name)
    
    if result.status == AuthStatus.SUCCESS:
        auth_manager.set_environment(result.profile)
        return result.profile
    else:
        if logger_instance:
            logger_instance.error(f"Authentication failed: {result.message}")
        else:
            print(f"Authentication failed: {result.message}")
        return None


def authenticate_with_callback(callback: Callable[[str], Any],
                              profile_name: Optional[str] = None,
                              app_name: str = "aws_app",
                              logger_instance: Optional[logging.Logger] = None) -> Any:
    """
    Authenticate and call a function with the authenticated profile.
    
    Args:
        callback: Function to call with authenticated profile name
        profile_name: Specific profile to use (None for interactive)
        app_name: Application name for history storage
        logger_instance: Optional logger instance
        
    Returns:
        Result of callback function or None if authentication failed
    """
    authenticated_profile = authenticate(profile_name, app_name, logger_instance)
    if authenticated_profile:
        return callback(authenticated_profile)
    return None


if __name__ == '__main__':
    # Example usage when run as standalone script
    print("AWS Authentication Manager - Standalone Test")
    print("=" * 50)
    
    # Configure logging for demo
    logging.basicConfig(level=logging.INFO)
    
    auth_manager = AWSAuthManager(app_name="auth_test")
    result = auth_manager.authenticate()
    
    if result.status == AuthStatus.SUCCESS:
        print(f"\n✓ Authentication successful!")
        print(f"Profile: {result.profile}")
        print(f"Message: {result.message}")
        
        # Set environment
        auth_manager.set_environment(result.profile)
        print(f"AWS_PROFILE environment variable set to: {result.profile}")
    else:
        print(f"\n✗ Authentication failed: {result.message}")