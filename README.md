# EC2 Drive Manager

A Python script to manage EBS volume swapping between EC2 instances.

## Features

- **AWS Authentication**: Uses the included `aws_auth_manager.py` for secure AWS profile management
- **Multi-Region Support**: Switch between AWS regions during operation
- **Instance Discovery**: Lists all EC2 instances with their attached EBS volumes
- **Configuration Backup**: Saves drive configurations as JSON files with timestamps
- **Volume Operations**: Detach, attach, and swap volumes between instances
- **Safety Features**: Skips root volumes and provides confirmation prompts
- **Restore Capability**: Restore original configurations from backups

## Prerequisites

1. **AWS CLI**: Must be installed and configured
2. **Python 3.7+**
3. **AWS Permissions**: Your AWS profile needs the following permissions:
   - `ec2:DescribeInstances`
   - `ec2:DescribeVolumes`
   - `ec2:AttachVolume`
   - `ec2:DetachVolume`

## Installation

1. Install dependencies:
   ```bash
   pip install -r requirements.txt
   ```

2. Ensure AWS CLI is configured with appropriate profiles

## Usage

### Basic Usage
```bash
python ec2_drive_manager.py
```

### Main Menu Options

1. **List all instances and volumes** - Shows current state of all EC2 instances
2. **Save current configurations** - Backs up all instance configurations to JSON
3. **Swap drives between two instances** - Interactive drive swapping workflow
4. **Restore from backup** - Restore volumes from saved configurations
5. **Change AWS region** - Switch to a different AWS region
6. **Exit**

### Drive Swap Workflow

When you select option 3, you'll enter the drive swap menu:

1. **Select two instances** (e.g., DB7 and Temp servers)
2. **Automatic backup** of current configurations
3. **Interactive operations menu**:
   - Detach volumes from Server 1
   - Detach volumes from Server 2
   - Attach Server 2's volumes to Server 1
   - Remove Server 2's volumes from Server 1
   - Restore Server 1's original volumes
   - Restore Server 2's original volumes

## File Structure

```
backups/
├── DB7_i-1234567890abcdef0_backup_20240918_104530.json
├── Temp_i-0987654321fedcba0_backup_20240918_104530.json
└── ...
```

## Safety Features

- **Root volume protection**: Never detaches/attaches root volumes (`/dev/sda1`, `/dev/xvda`)
- **Automatic backups**: Creates timestamped backups before operations
- **State monitoring**: Waits for volumes to reach proper states before proceeding
- **Error handling**: Comprehensive error checking and logging

## Configuration Files

Each backup JSON contains:
- Instance metadata (ID, name, type, state)
- Volume details (ID, device name, mount point, size, type)
- Timestamp information
- Network configuration

## Example Workflow

1. Start the script: `python ec2_drive_manager.py`
2. Choose option 5 to change regions if needed
3. Choose option 1 to see your instances
4. Choose option 2 to backup current state
5. Choose option 3 to begin drive swap
6. Select your DB7 and Temp servers
7. Follow the menu to swap drives:
   - Detach volumes from both servers
   - Attach Temp's volumes to DB7
   - Test your setup
   - Restore original configuration if needed

## Region Management

### Changing AWS Regions

The script supports switching between AWS regions during operation without restarting:

1. **From Main Menu**: Select option 5 "Change AWS region"
2. **Choose Region**: Select from the list of available regions or enter a custom region
3. **Automatic Validation**: The script tests connectivity before switching
4. **Instant Switch**: All subsequent operations use the new region

### Supported Regions

The script automatically detects all available AWS regions for your account. Common regions include:
- `us-east-1` (N. Virginia)
- `us-west-2` (Oregon)
- `eu-west-1` (Ireland)
- `ap-southeast-1` (Singapore)
- And many others...

### Region Display

The current region is always displayed in the main menu header for reference.

## Troubleshooting

- **Authentication issues**: Run `aws configure list` to verify your AWS setup
- **Permission errors**: Ensure your AWS user/role has the required EC2 permissions
- **Volume stuck in state**: Check AWS console for any constraints or dependencies
- **Timeout errors**: Large volumes may take longer to attach/detach

## Warning

⚠️ **Important**: This script modifies critical infrastructure. Always:
- Test in a development environment first
- Ensure you have current backups
- Understand the implications of volume swapping
- Have a rollback plan ready