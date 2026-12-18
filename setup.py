from setuptools import find_packages, setup

setup(
    name='changedetection.io-firecrawl-fetcher',
    version='0.0.1',
    description='Firecrawl fetcher for changedetection.io: monitor the websites that block other browsers, with screenshots, '
                'the Visual Selector and a usage overview',
    long_description=open('README.md', encoding='utf-8').read(),
    long_description_content_type='text/markdown',
    author='Leigh Morresi and the changedetection.io contributors',
    url='https://changedetection.io/plugins',
    project_urls={
        'Source': 'https://github.com/dgtlmoon/changedetection.io-firecrawl-fetcher',
        'Issues': 'https://github.com/dgtlmoon/changedetection.io-firecrawl-fetcher/issues',
        'changedetection.io': 'https://changedetection.io',
    },
    license='Apache-2.0',
    packages=find_packages(include=['changedetectionio_firecrawl_fetcher*']),
    package_data={'changedetectionio_firecrawl_fetcher': ['templates/*/*.html', 'static/*.svg']},
    # changedetection.io itself is not listed, this is installed into it. requests, Flask and loguru come with it
    install_requires=[],
    entry_points={'changedetectionio': ['firecrawl_fetcher = changedetectionio_firecrawl_fetcher.plugin']},
    python_requires='>=3.10',
    keywords='firecrawl, changedetection, website monitoring, bot protection, 403 access denied, web scraping, anti-bot, '
             'price monitoring, restock alerts',
    classifiers=[
        'Development Status :: 4 - Beta',
        'Environment :: Web Environment',
        'Intended Audience :: End Users/Desktop',
        'Topic :: Internet :: WWW/HTTP :: Site Management',
        'Programming Language :: Python :: 3',
    ],
)
