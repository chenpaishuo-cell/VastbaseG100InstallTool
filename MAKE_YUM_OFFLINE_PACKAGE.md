## 前言

很多时候我们遇到对安全性要求高的行业客户，都需要在离网环境下部署Vastbase数据库，但*并非所有的客户都准备了私有镜像源*，我已经遇到过五六起到了客户现场才发现脱网且无源的案例，现场准备受限于网络环境等因素会浪费大量的时间。

yum生态下构建本地镜像源的方法其实已经非常成熟了，在实施之前根据客户操作系统环境提前准备好repo包是很方便的事情。问题在于信创要求推进大量的鲲鹏920机器都是arm架构，在x86机器上跨架构准备镜像源包的卡点非常多，我迄今为止没有成功过，因为递归解析依赖的时候一旦**涉及到系统本底的libc**就会失败。

所以想要做aarch64的镜像源，最大的难点就是要找一个arm芯片的机器。目前广州片区的测试资源没有一台鲲鹏机器，我们只能找别的方法。那么现在对消费用户群体保有量最大、且开放生态的aarch64架构芯片——是Apple的M芯片。

因此，想要准备aarch64镜像源的大前提，是**有一台搭载M芯片的苹果电脑**。所幸现在M芯片的开销已经非常低，新发布的[基于M4的mac mini](https://item.jd.com/100171573564.html)在叠加电商平台满减+K12优惠+国补的情况下，最低可以下探到2999，如果借不到同事或者朋友的MacBook，可以考虑直接购入一台，用来当上网机或者homelab也十分合适。

> 如果有其它arm64芯片的Linux资源，直接创建虚拟机然后从《操作步骤》开始即可

![Apple-Mac-mini-hero (1)](https://geelao-oss.oss-cn-hangzhou.aliyuncs.com/db/202507031033162.jpg?x-oss-process=style/jpeg)

## aarch64环境的解决方案

言归正传，在M芯片上跑信创系统会有一些坑，我自己有一台M4 mac mini，所以下面的操作步骤全部以M4 mini为例。

首先第一件事，最富盛名的虚拟机软件**Parallel Desktop存在兼容性问题**，有很大概率出现grub引导失败无法安装系统的毛病（具体表现为在“Install xxx OS”敲回车之后闪一下黑屏立马回到选项菜单，无法继续）。

我测试了各种虚拟机软件，最后发现[UTM](https://mac.getutm.app/)（[AppStore安装链接](https://apps.apple.com/us/app/utm-virtual-machines/id1538878817)）的成功概率最高。

1. 安装UTM后，准备好对应系统的ISO。此处以麒麟V10 SP3为例：

   ![clipboard_2025-07-03_10-51](https://geelao-oss.oss-cn-hangzhou.aliyuncs.com/db/202507031052918.png?x-oss-process=style/jpeg)

2. 在UTM主界面中创建一个新虚拟机，并且**虚拟机类型选择“模拟”**：

   ![clipboard_2025-07-03_10-55](https://geelao-oss.oss-cn-hangzhou.aliyuncs.com/db/202507031055961.png?x-oss-process=style/jpeg)

3. 系统类型选择Linux，并加载下载好的ISO：

   ![clipboard_2025-07-03_10-2 (1)](https://geelao-oss.oss-cn-hangzhou.aliyuncs.com/db/202507031059268.png?x-oss-process=style/jpeg)

4. 在硬件配置中，架构选择ARM64(aarch64)，内存有条件给到8G以上（实测过小在安装过程中可能会失败）；

   CPU核心可以保持默认，如果要自定义，最好分配4核心以上，因为模拟效率较低，给太少核心可能半个小时都搞不定；

   存储空间32GB以上即可，反正即用即抛：

   ![clipboard_2025-07-03_10-59](https://geelao-oss.oss-cn-hangzhou.aliyuncs.com/db/202507031101029.png?x-oss-process=style/jpeg)

5. 启动虚拟机，并按常规安装流程走完即可，建议语言选择English，并开启网络：

   > ℹ **经验**
   >
   > 麒麟V10系列的系统，安装类型不能选择“Minimal”，否则会在安装过程中某些包安装失败，流程中止
   >
   > 选择默认的Server with UKUI GUI即可

   ![clipboard_2025-07-03_11-06](https://geelao-oss.oss-cn-hangzhou.aliyuncs.com/db/202507031219888.png?x-oss-process=style/jpeg)

   ![clipboard_2025-07-03_12-2](https://geelao-oss.oss-cn-hangzhou.aliyuncs.com/db/202507031219849.png?x-oss-process=style/jpeg)

   ![clipboard_2025-07-03_12-17](https://geelao-oss.oss-cn-hangzhou.aliyuncs.com/db/202507031220792.png?x-oss-process=style/jpeg)

   ![clipboard_2025-07-03_12-18](https://geelao-oss.oss-cn-hangzhou.aliyuncs.com/db/202507031220975.png?x-oss-process=style/jpeg)

6. 安装成功后，需要在UTM界面把挂载的操作系统ISO清除掉才能正常进入系统（否则会一直引导到安装程序），按照后续步骤继续操作即可。

   ![clipboard_2025-07-03_14-02](https://geelao-oss.oss-cn-hangzhou.aliyuncs.com/db/202507031403458.png?x-oss-process=style/jpeg)

   ![clipboard_2025-07-03_14-05](https://geelao-oss.oss-cn-hangzhou.aliyuncs.com/db/202507031406257.png?x-oss-process=style/jpeg)

   由于虚拟机效率较差，直接通过VM操作比较慢，我建议在窗口内ifconfig查到IP后就转ssh连接继续操作。



## 部分信创系统下载渠道

首先找“研发交付对接”群公告里的“[OS镜像链接](https://pan.baidu.com/s/16Tu8BIecckLWQE7AFBHSMg?pwd=yb2a)”有没有，很多下架的旧版本镜像会有存档（尤其是麒麟）

| 系统                                                         | 地址                                              |
| ------------------------------------------------------------ | ------------------------------------------------- |
| 麒麟Server V10<br />如果不放心可以在官网填个人资料申请试用<br />（但只会有最新的版本） | https://www.cnblogs.com/studyjobs/p/18732929      |
| 统信                                                         | https://www.chinauos.com/resource/download-server |
| Anolis                                                       | https://openanolis.cn/download                    |

## 操作步骤

### 虚拟机环境

ssh连接到已经开启的虚拟机

1. 新建文件夹

   ```sh
   mkdir -p vastbase.repo/{packages,repodata}
   cd vastbase.repo/packages
   ```

2. 用repotrack下载依赖包，并在本地源和互联网源之间反复切换补全

   不同的发行版、版本号之间对于rpm包的依赖关系有所不同，并且repotrack和dnf download操作是纵向解析，而yum安装查询依赖时则涉及到一定的横向解析。

   > ℹ **举例**
   >
   > Vastbase G100安装仅要求openssl-devel，
   >
   > 但实际上yum安装时需要对应的openssl openssl-libs openssl-devel都存在相同的版本，不然就会报冲突。

   因为这两个原因，在构建yum离线包时，不存在一个通解，需要针对每一个系统版本反复测试补包，直到yum install不报错为止。

   当前，G100 CM + oswatch组件总共需要以下基础包：

   ```
   zlib-devel libaio libuuid krb5-libs libicu libxslt tcl perl openldap pam openssl-devel libxml2 libaio-devel flex bison ncurses-devel glibc-devel patch readline-devel expect bzip2 gcc net-tools gdb fio perf iotop sysstat procps-ng iproute lsof dmidecode traceroute
   ```

   在构建离线镜像源的过程中，你很大概率还额外需要这些包，甚至更多：

   ```
   libicu-devel pam-devel libxml2-devel openssl-perl python3-libxml2 util-linux util-linux-devel util-linux-user
   ```

   我个人习惯并且推荐的流程是开两个tab，左边负责下载包以及测试rpm install，右边负责切换联网和本地源。

   - 先在/etc/yum.repos.d创建本地镜像源的配置：

     ```sh
     cat >> /etc/yum.repos.d/vastbase.repo.bak <<EOF
     [vastbase]
     name=Vastbase G100 aarch64
     baseurl=file:///root/vastbase.repo
     enabled=1
     gpgcheck=0
     EOF
     ```

   - 如果你的原厂repo文件名为kylin_aarch64.repo，则创建两个alias，用于快速切换分支

     ```sh
     # 2次createrepo是因为这个命令偶尔会因不明原因失败
     alias use_local='createrepo /root/vastbase.repo; createrepo /root/vastbase.repo; mv /etc/yum.repos.d/kylin_aarch64.repo /etc/yum.repos.d/kylin_aarch64.repo.bak; mv /etc/yum.repos.d/vastbase.repo.bak /etc/yum.repos.d/vastbase.repo; yum makecache'
     alias use_online='mv /etc/yum.repos.d/kylin_aarch64.repo.bak /etc/yum.repos.d/kylin_aarch64.repo; mv /etc/yum.repos.d/vastbase.repo /etc/yum.repos.d/vastbase.repo.bak; yum makecache'
     ```

   - 左侧窗口开始第一次下载依赖包

     ```sh
     dnf download --alldeps --resolve zlib-devel libaio libuuid krb5-libs libicu libxslt tcl perl openldap pam openssl-devel libxml2 libaio-devel flex bison ncurses-devel glibc-devel patch readline-devel expect bzip2 gcc net-tools gdb fio perf iotop sysstat procps-ng iproute lsof dmidecode traceroute
     ```

     ![clipboard_2025-11-24_14-33](https://geelao-oss.oss-cn-hangzhou.aliyuncs.com/db/20251124144141164.png)

   - 在右侧窗口切到本地源，然后在左侧窗口使用yum install测试安装，**切记不要带-y**

     ```sh
     # 右侧窗口
     use_local
     ```

     ```sh
     # 左侧窗口
     yum install zlib-devel libaio libuuid krb5-libs libicu libxslt tcl perl openldap pam openssl-devel libxml2 libaio-devel flex bison ncurses-devel glibc-devel patch readline-devel expect bzip2 gcc net-tools gdb fio perf iotop sysstat procps-ng iproute lsof dmidecode traceroute
     ```

     ![clipboard_2025-11-24_14-46](https://geelao-oss.oss-cn-hangzhou.aliyuncs.com/db/20251124144635499.png)

     此时安装会失败。在错误日志里一般留意开头的`- package xxx requires yyy ...`消息，这个`xxx`或者`yyy`就是我们要补的包。

   - 切换到在线源，并根据报错的内容将缺失的包补在download后面，再次下载

     ```sh
     # 右侧窗口
     use_online
     ```

     ```sh
     # 左侧窗口
     dnf download --alldeps --resolve ... krb5-devel libicu-devel openldap-servers ...
     # 补充：如果缺失的包涉及glibc，那么需要把glibc全家桶带上
     glibc glibc-devel glibc-help glibc-all-langpacks glibc-common
     ```

     ![clipboard_2025-11-24_15-40](https://geelao-oss.oss-cn-hangzhou.aliyuncs.com/db/20251124154035191.png)

   - 反复重试上述两步，直到yum install不再报错，即代表本地镜像源完整：

     ![clipboard_2025-11-24_15-44](https://geelao-oss.oss-cn-hangzhou.aliyuncs.com/db/20251124154435252.png)

     > 以麒麟V10 SP1为例，最后下载了这些包
     >
     > zlib-devel libaio libuuid krb5-libs libicu libxslt tcl perl openldap pam openssl-devel libxml2 libaio-devel flex bison ncurses-devel glibc-devel patch readline-devel expect bzip2 gcc net-tools gdb fio perf iotop sysstat procps-ng iproute lsof dmidecode traceroute krb5-devel libicu-devel openldap-servers pam-devel libxml2-devel zlib libselinux python3-libselinux util-linux util-linux-user gdb-headless glibc glibc-devel glibc-help glibc-all-langpacks glibc-common python3-libxml2 minizip util-linux-devel

3. 打包并取出

   ```sh
   cd /root
   tar czvf vastbase-repo-ky10sp3-aarch64.tar.gz vastbase.repo/
   ```

   ![clipboard_2025-07-03_17-38](https://geelao-oss.oss-cn-hangzhou.aliyuncs.com/db/202507031738117.png?x-oss-process=style/jpeg)

   通过scp直接取回文件：

   ```sh
   # 确保你已经exit退出ssh环境，回到mac系统
   cd ~/Downloads
   scp -rp root@192.168.x.x:/root/vastbase-repo-ky10sp3-aarch64.tar.gz ./
   ```

   ![clipboard_2025-07-03_17-45](https://geelao-oss.oss-cn-hangzhou.aliyuncs.com/db/202507031746559.png?x-oss-process=style/jpeg)

至此vm的操作完成，接下来可以将压缩包和安装包一并交付到客户环境中。

### 客户环境

将离线镜像包解压到某个位置，此处以/opt为例：

```sh
tar zxvf vastbase-repo-ky10sp3-aarch64.tar.gz -C /opt
```

写repo配置文件，同时可以把`/etc/yum.repos.d`里的原厂配置暂时移到别的地方：

```sh
# 可选
mkdir -p /etc/yum.repos.d/factory
mv /etc/yum.repos.d/*.repo /etc/yum.repos.d/factory/

vi /etc/yum.repos.d/vastbase.repo
```

```ini
[vastbase]
name=Vastbase G100 aarch64
baseurl=file:///root/vastbase.repo
enabled=1
gpgcheck=0
```

![clipboard_2025-07-11_16-31](https://geelao-oss.oss-cn-hangzhou.aliyuncs.com/db/202507111632757.png?x-oss-process=style/jpeg)

保存后，重刷缓存，即可按照正常的yum命令安装。

```sh
yum clean all && yum makecache
```

![clipboard_2025-07-11_16-2](https://geelao-oss.oss-cn-hangzhou.aliyuncs.com/db/202507111632441.png?x-oss-process=style/jpeg)