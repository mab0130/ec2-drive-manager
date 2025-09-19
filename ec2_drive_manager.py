#!/usr/bin/env python3
"""
EC2 Drive Manager - Swap EBS volumes between EC2 instances

This script allows you to:
1. List EC2 instances and their attached EBS volumes
2. Save drive configurations as JSON files
3. Swap drives between two EC2 instances
4. Restore original configurations

Author: Based on aws_auth_manager.py pattern
License: MIT License
"""

import json
import sys
import boto3
import time
from datetime import datetime
from pathlib import Path
from typing import Dict, List, Optional, Tuple
import logging
from dataclasses import dataclass, asdict
from aws_auth_manager import AWSAuthManager, AuthStatus

# Configure logging
logging.basicConfig(level=logging.INFO, format='%(asctime)s - %(levelname)s - %(message)s')
logger = logging.getLogger(__name__)

@dataclass
class VolumeConfig:
    """EBS Volume configuration"""
    volume_id: str
    device_name: str
    mount_point: Optional[str] = None
    size: int = 0
    volume_type: str = ""
    encrypted: bool = False
    state: str = ""
    availability_zone: str = ""
    tags: Dict[str, str] = None

    def __post_init__(self):
        if self.tags is None:
            self.tags = {}

@dataclass
class InstanceConfig:
    """EC2 Instance configuration"""
    instance_id: str
    instance_name: str
    instance_type: str
    state: str
    availability_zone: str
    volumes: List[VolumeConfig]
    private_ip: Optional[str] = None
    public_ip: Optional[str] = None
    backup_timestamp: str = ""

    def __post_init__(self):
        if not self.backup_timestamp:
            self.backup_timestamp = datetime.now().isoformat()

class EC2DriveManager:
    """Manages EBS volume operations between EC2 instances"""

    def __init__(self, profile_name: Optional[str] = None, region_name: Optional[str] = None):
        """Initialize the drive manager with AWS authentication"""
        self.profile_name = profile_name
        self.region_name = region_name
        self.session = None
        self.ec2_client = None
        self.ec2_resource = None
        self.backup_dir = Path.cwd() / 'backups'
        self.backup_dir.mkdir(parents=True, exist_ok=True)

        # Authenticate with AWS
        self._authenticate()

    def _authenticate(self):
        """Authenticate with AWS using the auth manager"""
        auth_manager = AWSAuthManager(app_name="ec2_drive_manager")
        result = auth_manager.authenticate(self.profile_name)

        if result.status != AuthStatus.SUCCESS:
            logger.error(f"AWS authentication failed: {result.message}")
            sys.exit(1)

        # Create AWS session
        self.session = boto3.Session(profile_name=result.profile, region_name=self.region_name)
        self.ec2_client = self.session.client('ec2')
        self.ec2_resource = self.session.resource('ec2')

        # Store the actual region being used
        self.current_region = self.ec2_client.meta.region_name
        logger.info(f"Successfully authenticated with profile: {result.profile}, region: {self.current_region}")

    def get_available_regions(self) -> List[str]:
        """Get list of available AWS regions"""
        try:
            response = self.ec2_client.describe_regions()
            regions = [region['RegionName'] for region in response['Regions']]
            return sorted(regions)
        except Exception as e:
            logger.error(f"Error getting regions: {e}")
            return ['us-east-1', 'us-west-2', 'eu-west-1', 'ap-southeast-1']  # Fallback list

    def change_region(self, new_region: str) -> bool:
        """Change to a different AWS region"""
        try:
            # Test if the region is valid by creating a client
            test_session = boto3.Session(profile_name=self.session.profile_name, region_name=new_region)
            test_client = test_session.client('ec2')

            # Test connectivity
            test_client.describe_regions(RegionNames=[new_region])

            # If successful, update our clients
            self.region_name = new_region
            self.session = test_session
            self.ec2_client = test_client
            self.ec2_resource = test_session.resource('ec2')
            self.current_region = new_region

            logger.info(f"Successfully changed to region: {new_region}")
            return True

        except Exception as e:
            logger.error(f"Error changing to region {new_region}: {e}")
            return False

    def region_change_menu(self):
        """Interactive region change menu"""
        current_region = self.current_region
        print(f"\nCurrent region: {current_region}")

        # Get available regions
        regions = self.get_available_regions()

        print("\nAvailable regions:")
        for i, region in enumerate(regions, 1):
            marker = " (current)" if region == current_region else ""
            print(f"  {i:2d}. {region}{marker}")

        print(f"  {len(regions) + 1:2d}. Enter custom region")
        print(f"  {len(regions) + 2:2d}. Cancel")

        try:
            choice = input(f"\nSelect region (1-{len(regions) + 2}): ").strip()

            if choice.isdigit():
                choice_num = int(choice)
                if 1 <= choice_num <= len(regions):
                    selected_region = regions[choice_num - 1]
                    if selected_region == current_region:
                        print("Already using that region.")
                        return

                    print(f"Changing to region: {selected_region}")
                    if self.change_region(selected_region):
                        print(f"✓ Successfully changed to {selected_region}")
                    else:
                        print(f"✗ Failed to change to {selected_region}")

                elif choice_num == len(regions) + 1:  # Custom region
                    custom_region = input("Enter region name (e.g., us-west-1): ").strip()
                    if custom_region:
                        print(f"Changing to region: {custom_region}")
                        if self.change_region(custom_region):
                            print(f"✓ Successfully changed to {custom_region}")
                        else:
                            print(f"✗ Failed to change to {custom_region}")

                elif choice_num == len(regions) + 2:  # Cancel
                    print("Region change cancelled.")

                else:
                    print("Invalid selection.")
            else:
                print("Invalid input.")

        except (ValueError, KeyboardInterrupt):
            print("Region change cancelled.")

    def get_instance_name(self, instance) -> str:
        """Extract instance name from tags"""
        if hasattr(instance, 'tags') and instance.tags:
            for tag in instance.tags:
                if tag['Key'] == 'Name':
                    return tag['Value']
        return f"Instance-{instance.instance_id}"

    def get_volume_tags(self, volume) -> Dict[str, str]:
        """Extract volume tags"""
        tags = {}
        if hasattr(volume, 'tags') and volume.tags:
            for tag in volume.tags:
                tags[tag['Key']] = tag['Value']
        return tags

    def get_mount_point(self, instance_id: str, device_name: str) -> Optional[str]:
        """Get mount point for a device (requires SSM or other method)"""
        # For now, return standard mappings - in production you'd use SSM
        device_mapping = {
            '/dev/sda1': '/',
            '/dev/xvda': '/',
            '/dev/sdf': '/data',
            '/dev/xvdf': '/data',
            '/dev/sdh': '/backup',
            '/dev/xvdh': '/backup'
        }
        return device_mapping.get(device_name)

    def list_instances(self) -> List[InstanceConfig]:
        """List all EC2 instances with their EBS volumes"""
        try:
            instances = list(self.ec2_resource.instances.all())
            instance_configs = []

            for instance in instances:
                # Skip terminated instances
                if instance.state['Name'] == 'terminated':
                    continue

                # Get volumes
                volumes = []
                for volume in instance.volumes.all():
                    # Find the attachment info
                    attachment = None
                    for attach in volume.attachments:
                        if attach['InstanceId'] == instance.instance_id:
                            attachment = attach
                            break

                    if attachment:
                        device_name = attachment['Device']
                        mount_point = self.get_mount_point(instance.instance_id, device_name)

                        volume_config = VolumeConfig(
                            volume_id=volume.volume_id,
                            device_name=device_name,
                            mount_point=mount_point,
                            size=volume.size,
                            volume_type=volume.volume_type,
                            encrypted=volume.encrypted,
                            state=volume.state,
                            availability_zone=volume.availability_zone,
                            tags=self.get_volume_tags(volume)
                        )
                        volumes.append(volume_config)

                instance_config = InstanceConfig(
                    instance_id=instance.instance_id,
                    instance_name=self.get_instance_name(instance),
                    instance_type=instance.instance_type,
                    state=instance.state['Name'],
                    availability_zone=instance.placement['AvailabilityZone'],
                    volumes=volumes,
                    private_ip=instance.private_ip_address,
                    public_ip=instance.public_ip_address
                )
                instance_configs.append(instance_config)

            return instance_configs

        except Exception as e:
            logger.error(f"Error listing instances: {e}")
            return []

    def save_instance_config(self, instance_config: InstanceConfig, suffix: str = "") -> str:
        """Save instance configuration to JSON file"""
        filename = f"{instance_config.instance_name}_{instance_config.instance_id}"
        if suffix:
            filename += f"_{suffix}"
        filename += f"_{datetime.now().strftime('%Y%m%d_%H%M%S')}.json"

        filepath = self.backup_dir / filename

        try:
            with open(filepath, 'w') as f:
                json.dump(asdict(instance_config), f, indent=2, default=str)

            logger.info(f"Saved configuration to: {filepath}")
            return str(filepath)

        except Exception as e:
            logger.error(f"Error saving configuration: {e}")
            return ""

    def load_instance_config(self, filepath: str) -> Optional[InstanceConfig]:
        """Load instance configuration from JSON file"""
        try:
            with open(filepath, 'r') as f:
                data = json.load(f)

            # Convert volumes back to VolumeConfig objects
            volumes = []
            for vol_data in data['volumes']:
                volumes.append(VolumeConfig(**vol_data))

            data['volumes'] = volumes
            return InstanceConfig(**data)

        except Exception as e:
            logger.error(f"Error loading configuration: {e}")
            return None

    def display_instances(self, instances: List[InstanceConfig]):
        """Display instances in a formatted table"""
        print("\n" + "="*80)
        print("EC2 INSTANCES AND ATTACHED VOLUMES")
        print("="*80)

        for i, instance in enumerate(instances, 1):
            print(f"\n{i}. {instance.instance_name} ({instance.instance_id})")
            print(f"   Type: {instance.instance_type}, State: {instance.state}")
            print(f"   AZ: {instance.availability_zone}")
            if instance.private_ip:
                print(f"   Private IP: {instance.private_ip}")
            if instance.public_ip:
                print(f"   Public IP: {instance.public_ip}")

            if instance.volumes:
                print("   Attached Volumes:")
                for vol in instance.volumes:
                    mount_info = f" -> {vol.mount_point}" if vol.mount_point else ""
                    print(f"     • {vol.volume_id} ({vol.device_name}{mount_info})")
                    print(f"       {vol.size}GB {vol.volume_type}, Encrypted: {vol.encrypted}")
            else:
                print("   No attached volumes")

    def wait_for_volume_state(self, volume_id: str, target_state: str, timeout: int = 300) -> bool:
        """Wait for volume to reach target state"""
        start_time = time.time()

        while time.time() - start_time < timeout:
            try:
                response = self.ec2_client.describe_volumes(VolumeIds=[volume_id])
                current_state = response['Volumes'][0]['State']

                if current_state == target_state:
                    return True
                elif current_state == 'error':
                    logger.error(f"Volume {volume_id} entered error state")
                    return False

                print(f"Volume {volume_id} state: {current_state}, waiting for {target_state}...")
                time.sleep(5)

            except Exception as e:
                logger.error(f"Error checking volume state: {e}")
                return False

        logger.error(f"Timeout waiting for volume {volume_id} to reach {target_state}")
        return False

    def detach_volume(self, volume_id: str, instance_id: str, force: bool = False) -> bool:
        """Detach a volume from an instance"""
        try:
            logger.info(f"Detaching volume {volume_id} from instance {instance_id}")

            self.ec2_client.detach_volume(
                VolumeId=volume_id,
                InstanceId=instance_id,
                Force=force
            )

            # Wait for detachment
            if self.wait_for_volume_state(volume_id, 'available'):
                logger.info(f"Successfully detached volume {volume_id}")
                return True
            else:
                logger.error(f"Failed to detach volume {volume_id}")
                return False

        except Exception as e:
            logger.error(f"Error detaching volume {volume_id}: {e}")
            return False

    def attach_volume(self, volume_id: str, instance_id: str, device_name: str) -> bool:
        """Attach a volume to an instance"""
        try:
            logger.info(f"Attaching volume {volume_id} to instance {instance_id} as {device_name}")

            self.ec2_client.attach_volume(
                VolumeId=volume_id,
                InstanceId=instance_id,
                Device=device_name
            )

            # Wait for attachment
            if self.wait_for_volume_state(volume_id, 'in-use'):
                logger.info(f"Successfully attached volume {volume_id}")
                return True
            else:
                logger.error(f"Failed to attach volume {volume_id}")
                return False

        except Exception as e:
            logger.error(f"Error attaching volume {volume_id}: {e}")
            return False

    def select_instances(self, instances: List[InstanceConfig]) -> Tuple[Optional[InstanceConfig], Optional[InstanceConfig]]:
        """Let user select two instances for drive swapping"""
        if len(instances) < 2:
            print("Error: Need at least 2 instances for drive swapping")
            return None, None

        self.display_instances(instances)

        try:
            print(f"\nSelect two instances for drive swapping:")
            server1_idx = int(input("Enter number for Server 1 (source): ")) - 1
            server2_idx = int(input("Enter number for Server 2 (temp): ")) - 1

            if (0 <= server1_idx < len(instances) and
                0 <= server2_idx < len(instances) and
                server1_idx != server2_idx):

                return instances[server1_idx], instances[server2_idx]
            else:
                print("Invalid selection")
                return None, None

        except (ValueError, KeyboardInterrupt):
            return None, None

    def drive_swap_menu(self):
        """Main menu for drive swapping operations"""
        while True:
            print("\n" + "="*60)
            print("EC2 DRIVE SWAP MANAGER")
            print("="*60)
            print(f"Current Region: {self.current_region}")
            print("="*60)
            print("1. List all instances and volumes")
            print("2. Save current configurations")
            print("3. Swap drives between two instances")
            print("4. Restore from backup")
            print("5. Change AWS region")
            print("6. Exit")

            try:
                choice = input("\nSelect option: ").strip()

                if choice == '1':
                    instances = self.list_instances()
                    self.display_instances(instances)

                elif choice == '2':
                    instances = self.list_instances()
                    if not instances:
                        print("No instances found")
                        continue

                    print("\nSaving configurations...")
                    for instance in instances:
                        filepath = self.save_instance_config(instance, "backup")
                        print(f"Saved: {instance.instance_name} -> {filepath}")

                elif choice == '3':
                    self.perform_drive_swap()

                elif choice == '4':
                    self.restore_from_backup()

                elif choice == '5':
                    self.region_change_menu()

                elif choice == '6':
                    print("Exiting...")
                    break

                else:
                    print("Invalid choice")

            except KeyboardInterrupt:
                print("\nExiting...")
                break

    def perform_drive_swap(self):
        """Perform the drive swap operation"""
        instances = self.list_instances()
        if not instances:
            print("No instances found")
            return

        server1, server2 = self.select_instances(instances)
        if not server1 or not server2:
            return

        print(f"\nSelected instances:")
        print(f"Server 1: {server1.instance_name} ({server1.instance_id})")
        print(f"Server 2: {server2.instance_name} ({server2.instance_id})")

        # Save current configurations
        print("\nSaving current configurations...")
        config1_path = self.save_instance_config(server1, "pre_swap")
        config2_path = self.save_instance_config(server2, "pre_swap")

        # Show swap menu
        while True:
            print(f"\n--- DRIVE SWAP OPERATIONS ---")
            print(f"1. Detach all volumes from {server1.instance_name}")
            print(f"2. Detach all volumes from {server2.instance_name}")
            print(f"3. Attach {server2.instance_name} volumes to {server1.instance_name}")
            print(f"4. Remove {server2.instance_name} volumes from {server1.instance_name}")
            print(f"5. Restore {server1.instance_name} original volumes")
            print(f"6. Restore {server2.instance_name} original volumes")
            print("7. Back to main menu")

            try:
                choice = input("\nSelect operation: ").strip()

                if choice == '1':
                    self.detach_all_volumes(server1)
                elif choice == '2':
                    self.detach_all_volumes(server2)
                elif choice == '3':
                    self.attach_volumes_to_instance(server2, server1)
                elif choice == '4':
                    self.detach_volumes_from_instance(server2, server1)
                elif choice == '5':
                    self.restore_instance_volumes(config1_path)
                elif choice == '6':
                    self.restore_instance_volumes(config2_path)
                elif choice == '7':
                    break
                else:
                    print("Invalid choice")

            except KeyboardInterrupt:
                break

    def detach_all_volumes(self, instance: InstanceConfig):
        """Detach all volumes from an instance"""
        print(f"\nDetaching all volumes from {instance.instance_name}...")

        for volume in instance.volumes:
            if volume.device_name != '/dev/sda1' and volume.device_name != '/dev/xvda':  # Don't detach root volume
                success = self.detach_volume(volume.volume_id, instance.instance_id)
                if success:
                    print(f"✓ Detached {volume.volume_id}")
                else:
                    print(f"✗ Failed to detach {volume.volume_id}")
            else:
                print(f"⚠ Skipping root volume {volume.volume_id}")

    def attach_volumes_to_instance(self, source_instance: InstanceConfig, target_instance: InstanceConfig):
        """Attach volumes from source instance to target instance"""
        print(f"\nAttaching {source_instance.instance_name} volumes to {target_instance.instance_name}...")

        for volume in source_instance.volumes:
            if volume.device_name != '/dev/sda1' and volume.device_name != '/dev/xvda':  # Don't attach root volumes
                success = self.attach_volume(volume.volume_id, target_instance.instance_id, volume.device_name)
                if success:
                    print(f"✓ Attached {volume.volume_id} as {volume.device_name}")
                else:
                    print(f"✗ Failed to attach {volume.volume_id}")
            else:
                print(f"⚠ Skipping root volume {volume.volume_id}")

    def detach_volumes_from_instance(self, source_instance: InstanceConfig, target_instance: InstanceConfig):
        """Detach source instance volumes from target instance"""
        print(f"\nDetaching {source_instance.instance_name} volumes from {target_instance.instance_name}...")

        for volume in source_instance.volumes:
            if volume.device_name != '/dev/sda1' and volume.device_name != '/dev/xvda':
                success = self.detach_volume(volume.volume_id, target_instance.instance_id)
                if success:
                    print(f"✓ Detached {volume.volume_id}")
                else:
                    print(f"✗ Failed to detach {volume.volume_id}")

    def restore_instance_volumes(self, config_path: str):
        """Restore instance volumes from backup configuration"""
        if not config_path or not Path(config_path).exists():
            print("Configuration file not found")
            return

        config = self.load_instance_config(config_path)
        if not config:
            return

        print(f"\nRestoring volumes for {config.instance_name}...")

        for volume in config.volumes:
            if volume.device_name != '/dev/sda1' and volume.device_name != '/dev/xvda':
                success = self.attach_volume(volume.volume_id, config.instance_id, volume.device_name)
                if success:
                    print(f"✓ Restored {volume.volume_id} as {volume.device_name}")
                else:
                    print(f"✗ Failed to restore {volume.volume_id}")

    def restore_from_backup(self):
        """Restore configurations from backup files"""
        backup_files = list(self.backup_dir.glob("*.json"))

        if not backup_files:
            print("No backup files found")
            return

        print("\nAvailable backup files:")
        for i, filepath in enumerate(backup_files, 1):
            print(f"{i}. {filepath.name}")

        try:
            choice = int(input("\nSelect backup file to restore: ")) - 1
            if 0 <= choice < len(backup_files):
                self.restore_instance_volumes(str(backup_files[choice]))
            else:
                print("Invalid selection")
        except (ValueError, KeyboardInterrupt):
            pass


def main():
    """Main entry point"""
    try:
        manager = EC2DriveManager()
        manager.drive_swap_menu()
    except KeyboardInterrupt:
        print("\nOperation cancelled by user")
    except Exception as e:
        logger.error(f"Unexpected error: {e}")


if __name__ == '__main__':
    main()