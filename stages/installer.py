#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
HAS单机安装流程管理器
完全复刻原shell脚本的 has_db_install() 函数
"""

from typing import Dict
from core.ssh_base import SSHBase
from stages.install_steps import CreateUser, ExtractPackage, GsPreinstall, GsInstall
from utils.xml_generator import XMLGenerator
from utils.db_validator import DBValidator


class HASInstaller:
    """
    HAS单机安装流程管理器
    
    完全复刻原shell脚本逻辑：
    1. 配置hostname
    2. 卸载残余
    3. 创建用户和目录
    4. 解压HAS包
    5. 配置XML文件
    6. 上传License
    7. gs_preinstall
    8. gs_install
    9. 添加bash参数
    """
    
    def __init__(self, ssh_base: SSHBase, config: Dict, local_has_package: str, local_vastbase_package: str):
        """
        初始化HAS安装流程
        
        Args:
            ssh_base: SSH执行器实例
            config: 配置字典
            local_has_package: 本地HAS安装包路径
            local_vastbase_package: 本地Vastbase安装包路径
        """
        self.ssh = ssh_base
        self.config = config
        self.local_has_package = local_has_package
        self.local_vastbase_package = local_vastbase_package
        self.results = {}
    
    def run(self) -> bool:
        """
        执行HAS单机安装流程
        
        Returns:
            bool: 成功返回 True
        """
        print("=" * 80)
        print("HAS单机安装流程")
        print("=" * 80)
        
        # 步骤1: 配置hostname
        print("\n[步骤1/9] 配置hostname...")
        if not self._configure_hostname():
            print("✗ 配置hostname失败")
            return False
        print("✓ 配置hostname成功")
        
        # 步骤2: 卸载残余
        print("\n[步骤2/9] 卸载数据库残余...")
        if not self._cleanup_residual():
            print("✗ 卸载残余失败")
            return False
        print("✓ 卸载残余成功")
        
        # 步骤3: 创建用户和目录
        print("\n[步骤3/9] 创建用户和目录...")
        create_user = CreateUser(
            self.ssh,
            username=self.config.get('USERNAME', 'vastbase'),
            groupname=self.config.get('GROUPNAME', 'vastbase'),
            password=self.config.get('OS_PASSWORD', 'Vastbase@123')
        )
        
        if not create_user.run(
            data_dir=self.config.get('DATA_DIR', '/data/vastbase'),
            backup_dir=self.config.get('BACKUP_DIR', '/backup/vastbase')
        ):
            print("✗ 创建用户和目录失败")
            return False
        print("✓ 创建用户和目录成功")
        
        # 步骤4: 解压HAS包
        print("\n[步骤4/9] 解压HAS安装包...")
        extract = ExtractPackage(
            ssh=self.ssh,
            remote_dir=self.config.get('SOFT_SITE', '/home/vastbase/soft'),
            local_has_package=self.local_has_package,
            local_vastbase_package=self.local_vastbase_package
        )
        
        if not extract.run():
            print("✗ 解压安装包失败")
            return False
        print("✓ 解压安装包成功")
        
        # 步骤5: 配置XML文件
        print("\n[步骤5/9] 生成XML配置文件...")
        xml_content = XMLGenerator.generate_single_node_xml(self.config)
        xml_path = f"{self.config.get('SOFT_SITE', '/home/vastbase/soft')}/vastbase-installer/single_node.xml"
        
        # 上传XML文件
        # 先保存到本地临时文件
        import tempfile
        with tempfile.NamedTemporaryFile(mode='w', suffix='.xml', delete=False) as f:
            f.write(xml_content)
            temp_xml_path = f.name
        
        try:
            if not self.ssh.upload_file_scp(temp_xml_path, xml_path):
                print("✗ 上传XML文件失败")
                return False
            print(f"✓ XML配置文件已上传: {xml_path}")
        finally:
            import os
            os.unlink(temp_xml_path)
        
        # 步骤6: 上传License（如果存在）
        print("\n[步骤6/9] 上传License...")
        if not self._upload_license():
            print("⚠ License上传失败，将使用临时许可证")
        else:
            print("✓ License上传成功")
        
        # 步骤7: gs_preinstall
        print("\n[步骤7/9] 执行gs_preinstall...")
        gs_preinstall = GsPreinstall(self.ssh)
        
        script_dir = f"{self.config.get('SOFT_SITE', '/home/vastbase/soft')}/vastbase-installer/script"
        log_path = f"{self.config.get('SOFT_SITE', '/home/vastbase/soft')}/install.log"
        env_file = f"/home/{self.config.get('USERNAME', 'vastbase')}/.Vastbase"
        
        if not gs_preinstall.run(
            script_dir=script_dir,
            username=self.config.get('USERNAME', 'vastbase'),
            groupname=self.config.get('GROUPNAME', 'vastbase'),
            xml_path=xml_path,
            log_path=log_path,
            env_file=env_file,
            user_password=self.config.get('OS_PASSWORD', 'Vastbase@123'),
            timeout=600
        ):
            print("✗ gs_preinstall失败")
            return False
        print("✓ gs_preinstall成功")
        
        # 步骤8: gs_install
        print("\n[步骤8/9] 执行gs_install...")
        gs_install = GsInstall(self.ssh)
        
        if not gs_install.run(
            script_dir=script_dir,
            xml_path=xml_path,
            db_password=self.config.get('DB_PASSWORD', 'Vastbase@123'),
            db_compatibility=self.config.get('DB_COMPATIBILITY', 'A'),
            timeout=1200
        ):
            print("✗ gs_install失败")
            return False
        print("✓ gs_install成功")
        
        # 步骤9: 验证安装
        print("\n[步骤9/9] 验证数据库安装...")
        validator = DBValidator(self.ssh)
        
        if not validator.full_verify(
            host="127.0.0.1",
            port=self.config.get('PGPORT', 5432),
            user=self.config.get('USERNAME', 'vastbase'),
            password=self.config.get('DB_PASSWORD', 'Vastbase@123')
        ):
            print("⚠ 数据库验证失败，但安装流程已完成")
            return True
        
        print("\n" + "=" * 80)
        print("✅ HAS单机安装流程完成")
        print("=" * 80)
        return True
    
    def _configure_hostname(self) -> bool:
        """配置hostname为vdb1"""
        cmd = '''
# 设置hostname为vdb1
sudo hostnamectl set-hostname vdb1

# 添加到/etc/hosts
if grep -q "vdb1" /etc/hosts; then
    sudo sed -i "/vdb1/d" /etc/hosts
fi
echo "127.0.0.1   vdb1" | sudo tee -a /etc/hosts

echo "hostname已设置为vdb1"
'''
        stdout, stderr, code = self.ssh.execute_command(cmd)
        return code == 0
    
    def _cleanup_residual(self) -> bool:
        """清理数据库残余"""
        cmd = '''
# 停止服务
sudo systemctl stop vastbase 2>/dev/null || true
sudo systemctl disable vastbase 2>/dev/null || true

# 删除服务文件
sudo rm -f /etc/systemd/system/vastbase.service
sudo systemctl daemon-reload

# 清理进程
sudo pkill -9 -u vastbase 2>/dev/null || true
sudo killall -9 gaussdb has_agent has_server om_monitor 2>/dev/null || true

# 清理目录
sudo rm -rf /data/vastbase/* 2>/dev/null || true
sudo rm -rf /home/vastbase/vasthome 2>/dev/null || true
sudo rm -rf /home/vastbase/soft/* 2>/dev/null || true

echo "数据库残余已清理"
'''
        stdout, stderr, code = self.ssh.execute_command(cmd)
        return code == 0
    
    def _upload_license(self) -> bool:
        """上传License文件到 $SOFT_SITE/vastbase-installer/license
        
        注意：license是文件名，不是目录。gs_preinstall和gs_install会自动识别并安装。
        """
        # 检查配置中是否有License路径
        license_file = self.config.get('LICENSE_FILE', '')
        
        if not license_file:
            print("未配置License文件，跳过")
            return False
        
        import os
        if not os.path.exists(license_file):
            print(f"License文件不存在: {license_file}")
            return False
        
        # 目标路径：$SOFT_SITE/vastbase-installer/license (文件名，不是目录)
        soft_site = self.config.get('SOFT_SITE', '/home/vastbase/soft')
        remote_path = f"{soft_site}/vastbase-installer/license"
        
        # 上传License文件
        if not self.ssh.upload_file_scp(license_file, remote_path):
            print(f"✗ 上传License失败")
            return False
        
        # 设置文件所有者
        username = self.config.get('USERNAME', 'vastbase')
        groupname = self.config.get('GROUPNAME', 'vastbase')
        cmd = f"sudo chown {username}:{groupname} {remote_path}"
        stdout, stderr, code = self.ssh.execute_command(cmd)
        
        if code != 0:
            print(f"⚠ 设置License所有者失败: {stderr}")
            return False
        
        print(f"✓ License已上传到: {remote_path}")
        return True
