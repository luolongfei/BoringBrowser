# 0001 · 页面预测加载

[补丁](0001-default-no-preloading.patch)仅把[预加载偏好](https://chromium.googlesource.com/chromium/src/+/320e043c27115e490236803d38a3bac84239eff5/chrome/browser/preloading/preloading_prefs.cc)的注册默认值改成关闭。保留显式选择与管理策略。默认构建不应用。

```sh
bash core/build.sh --prepare
bash core/build.sh --probe
```

`--probe` 分别编译原始、修改、回退后的目标文件。修改后哈希须变化，回退后须与原始一致。

## 启用条件

1. 同机、同版本、独立测试目录，交替运行完整浏览器。基线须实际发出预测请求。
2. 覆盖停留后关闭、点击预测链接、普通跳转和表单提交。记录请求数、字节数、PSS、CPU、导航耗时中位数和 P95、样本量及成功率。
3. 收益须超过测量波动，导航、显式偏好和管理策略无回归。达标后再移入 `core/patches/`。
