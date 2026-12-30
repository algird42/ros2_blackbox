from setuptools import setup

name = 'ros2_blackbox'
setup(
    name=name, version='0.6.0', packages=[name],
    data_files=[
        ('share/ament_index/resource_index/packages', ['resource/' + name]),
        ('share/' + name, ['package.xml']),
    ],
    install_requires=['setuptools', 'psutil'],
    tests_require=['pytest'],
    license='Apache-2.0',
    entry_points={'ros2cli.command': ['blackbox = ros2_blackbox.command:BlackBox']},
)
